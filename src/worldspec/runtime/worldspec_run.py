#!/usr/bin/env python3
"""worldspec-run: the container entrypoint. Standard library only.

Every start rebuilds the server folder from the image (/papermc/spec) and keeps only
player state from the volume (/data):

  /data/worlds/<name>/          persistent worlds
  /data/player/<dir>/           the default world's player folders (26.x: players/, data/)
  /data/server/<file>           bans, ops, whitelist, user cache
  /data/plugins/<Folder>/<dir>/ each plugin's `keep` directories

Usage:
  worldspec-run              prepare the server, start Paper, run the startup commands
  worldspec-run prepare      only prepare the server folder (for debugging)
  worldspec-run audit        list plugin files that would be lost on the next restart
  worldspec-run console [command ...]
                             run one console command (or open a prompt) on the running server
"""

import fcntl
import json
import os
import re
import secrets
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

SPEC = Path(os.environ.get("WORLDSPEC_SPEC", "/papermc/spec"))
SERVER = Path(os.environ.get("WORLDSPEC_SERVER", "/papermc/server"))
DATA = Path(os.environ.get("WORLDSPEC_DATA", "/data"))
READY = Path(os.environ.get("WORLDSPEC_READY", "/tmp/worldspec-ready"))
RCON_PORT = int(os.environ.get("WORLDSPEC_RCON_PORT", "25575"))
STOP_TIMEOUT = int(os.environ.get("WORLDSPEC_STOP_TIMEOUT", "120"))
DONE = re.compile(r"\bDone \([\d.,]+m?s\)!")
ENV_REF = re.compile(r"\$\{env:([A-Za-z_][A-Za-z0-9_]*)\}")
TEXT_SUFFIXES = {".yml", ".yaml", ".json", ".properties", ".conf", ".toml", ".txt", ".cfg", ".ini"}


def log(msg):
    print(f"[worldspec] {msg}", flush=True)


def load_plan(spec=SPEC):
    return json.loads((spec / "plan.json").read_text(encoding="utf-8"))


# ------------------------------------------------------------------ prepare

def _clear(path: Path):
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def _link(link: Path, target: Path):
    link.parent.mkdir(parents=True, exist_ok=True)
    _clear(link)
    link.symlink_to(target, target_is_directory=target.is_dir())


def _copy_files(src_root: Path, dst_root: Path, env, only=None):
    """Copy config files, filling in ${env:NAME}. `only`: relative paths to copy (default: all)."""
    missing = set()
    sources = sorted(src_root.rglob("*")) if only is None else [src_root / rel for rel in only]
    for src in sources:
        if not src.is_file():
            continue
        dst = dst_root / src.relative_to(src_root)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.suffix in TEXT_SUFFIXES:
            text = src.read_text(encoding="utf-8")

            def sub(m):
                if m.group(1) not in env:
                    missing.add(m.group(1))
                    return m.group(0)
                return env[m.group(1)]

            dst.write_text(ENV_REF.sub(sub, text), encoding="utf-8")
        else:
            shutil.copyfile(src, dst)
    if missing:
        raise SystemExit(f"[worldspec] config files reference unset environment variables: {', '.join(sorted(missing))}")


def prepare(plan, spec=SPEC, server=SERVER, data=DATA, env=None):
    """Rebuild the server folder. Returns (commands to run, rcon password, worlds to move after creation)."""
    env = dict(os.environ if env is None else env)
    if str(env.get("EULA", "")).lower() != "true":
        raise SystemExit("[worldspec] set EULA=true to accept the Minecraft EULA (https://aka.ms/MinecraftEULA)")

    server.mkdir(parents=True, exist_ok=True)
    for child in server.iterdir():
        _clear(child)
    (server / "server.jar").symlink_to(spec / "server.jar")

    plugins = server / "plugins"
    plugins.mkdir()
    for jar in sorted((spec / "plugins").glob("*.jar")):
        (plugins / jar.name).symlink_to(jar)
    if (spec / "files").is_dir():
        _copy_files(spec / "files", server, env)

    for pid, info in sorted(plan["plugins"].items()):
        for keep in info.get("keep", []):
            rel = keep.rstrip("/")
            target = data / "plugins" / info["folder"] / rel
            target.mkdir(parents=True, exist_ok=True)
            link = plugins / info["folder"] / rel
            if link.exists() and not link.is_symlink():
                raise SystemExit(f"[worldspec] spec files write into kept folder plugins/{info['folder']}/{rel}")
            _link(link, target)

    worlds = server / "worlds"
    worlds.mkdir()
    layout = plan.get("layout", "legacy")
    level = server / plan.get("level", f"worlds/{plan['defaultWorld']}")
    present = {}
    relocate = {}
    for w in plan["worlds"]:
        name = w["name"]
        place = server / w.get("path", f"worlds/{name}")
        place.parent.mkdir(parents=True, exist_ok=True)
        if w["lifecycle"] == "persistent":
            home = data / "worlds" / name
            present[name] = _has_world(home)
            if not present[name]:
                if w["folder"]:
                    if home.exists():
                        shutil.rmtree(home)
                    shutil.copytree(spec / w["folder"], home)
                    log(f"world {name}: created from the image")
                else:
                    # Multiverse will not create a world into an existing folder (or link), so it is
                    # generated in place and moved to the volume right after (see relocate()).
                    relocate[name] = (place, home, w["specHash"])
                    log(f"world {name}: will be generated, then moved to the volume")
                    continue
                (home / ".worldspec.json").write_text(json.dumps({"specHash": w["specHash"]}))
            else:
                _drift_check(home, w)
            _link(place, home)
        else:
            present[name] = bool(w["folder"])
            if w["folder"]:
                shutil.copytree(spec / w["folder"], place)

    # Player state in the level folder. Before 26.1 a persistent default world already holds it.
    dw = next(w for w in plan["worlds"] if w["name"] == plan["defaultWorld"])
    if layout == "dimensions" or dw["lifecycle"] == "rebuilt":
        level.mkdir(parents=True, exist_ok=True)
        for d in plan["playerData"]:
            target = data / "player" / d
            target.mkdir(parents=True, exist_ok=True)
            _link(level / d, target)

    # Server-wide player state: bans, ops, whitelist, name cache.
    for name in plan.get("serverState", []):
        target = data / "server" / name
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text("[]\n")
        _link(server / name, target)

    # Minecraft refuses symlinks inside world folders unless their targets are allow-listed. It reads the
    # list from the folder that holds the worlds (bukkit.yml world-container), so write it there too.
    allow = f"[prefix]{data.resolve()}/\n"
    for folder in (server, worlds):
        (folder / "allowed_symlinks.txt").write_text(allow)

    password = secrets.token_urlsafe(24)
    props = (spec / "server.properties").read_text(encoding="utf-8")
    props += f"enable-rcon=true\nrcon.port={RCON_PORT}\nrcon.password={password}\nbroadcast-rcon-to-ops=false\n"
    (server / "server.properties").write_text(props, encoding="utf-8")
    (server / "eula.txt").write_text("eula=true\n")

    todo = []
    for c in plan["commands"]:
        when = c.get("when", "always")
        if when.startswith("if-present:") and not present.get(when.split(":", 1)[1]):
            continue
        if when.startswith("if-missing:") and present.get(when.split(":", 1)[1]):
            continue
        todo.append(c)
    return todo, password, relocate


def _has_world(home: Path):
    return (home / "level.dat").exists() or (home / "region").is_dir()


def _drift_check(home: Path, w):
    marker = home / ".worldspec.json"
    try:
        applied = json.loads(marker.read_text()).get("specHash")
    except (OSError, ValueError):
        applied = None
    if applied and applied != w["specHash"]:
        log(f"WARNING: world {w['name']}: map/builds changed since it was created; "
            f"the persistent world keeps its terrain (delete /data/worlds/{w['name']} to recreate it)")


# ------------------------------------------------------------------ rcon

class Rcon:
    AUTH, COMMAND, RESPONSE = 3, 2, 0

    def __init__(self, host, port, password, timeout=10):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.next_id = 1
        rid = self._send(self.AUTH, password)
        while True:  # some servers send an empty RESPONSE before the AUTH_RESPONSE (type 2)
            got, kind, _ = self._recv()
            if got == -1:
                raise ConnectionError("RCON authentication failed")
            if kind == 2 and got == rid:
                break

    def _send(self, kind, body):
        rid = self.next_id
        self.next_id += 1
        payload = struct.pack("<ii", rid, kind) + body.encode("utf-8") + b"\x00\x00"
        self.sock.sendall(struct.pack("<i", len(payload)) + payload)
        return rid

    def _read(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.sock.recv(n - len(buf))
            if not chunk:
                raise ConnectionError("RCON connection closed")
            buf += chunk
        return buf

    def _recv(self):
        (length,) = struct.unpack("<i", self._read(4))
        data = self._read(length)
        rid, kind = struct.unpack("<ii", data[:8])
        return rid, kind, data[8:-2].decode("utf-8", "replace")

    def command(self, cmd):
        rid = self._send(self.COMMAND, cmd)
        parts = []
        while True:
            got, _, body = self._recv()
            if got == rid:
                parts.append(body)
            if len(body) < 4096:  # responses longer than 4096 bytes arrive in several packets
                break
        return "".join(parts)

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def _clean(text):
    return re.sub(r"§.", "", text).strip()


def relocate_world(rcon, name, place: Path, home: Path, spec_hash, plan, patterns):
    """Move a newly created persistent world onto the volume: unload, move, link, load."""
    t = plan.get("relocate", {"unload": "mv unload {world}", "load": "mv load {world}"})
    for step in ("unload", None, "load"):
        if step is None:
            home.parent.mkdir(parents=True, exist_ok=True)
            if home.exists():
                shutil.rmtree(home)
            shutil.move(str(place), str(home))
            (home / ".worldspec.json").write_text(json.dumps({"specHash": spec_hash}))
            place.symlink_to(home, target_is_directory=True)
            continue
        cmd = t[step].format(world=name)
        reply = _clean(rcon.command(cmd))
        bad = any(p.lower() in reply.lower() for p in patterns)
        log(f"{'FAILED ' if bad else ''}> {cmd}  (moving world {name} to the volume)" + (f"\n    {reply}" if reply else ""))
        if bad:
            return False
    return True


def run_commands(cmds, password, plan, relocate=None, rcon_factory=Rcon):
    """Returns the number of failed commands."""
    relocate = relocate or {}
    patterns = plan.get("failPatterns", [])
    failed = 0
    rcon = None
    for attempt in range(30):
        try:
            rcon = rcon_factory("127.0.0.1", RCON_PORT, password)
            break
        except OSError:
            time.sleep(1)
    if rcon is None:
        log("ERROR: could not connect to RCON")
        return len(cmds) or 1
    try:
        for c in cmds:
            reply = _clean(rcon.command(c["cmd"]))
            bad = any(p.lower() in reply.lower() for p in patterns)
            log(f"{'FAILED ' if bad else ''}> {c['cmd']}  ({c['origin']})" + (f"\n    {reply}" if reply else ""))
            failed += bad
            when = c.get("when", "")
            if not bad and when.startswith("if-missing:") and when.split(":", 1)[1] in relocate:
                name = when.split(":", 1)[1]
                failed += not relocate_world(rcon, name, *relocate[name], plan, patterns)
    finally:
        rcon.close()
    return failed


# ------------------------------------------------------------------ run

def java_command(plan, env):
    mem = env.get("MEMORY") or plan["jvm"].get("memory", "4G")
    flags = plan["jvm"].get("flags", []) + shlex.split(env.get("JAVA_OPTS", ""))
    base = shlex.split(env.get("WORLDSPEC_JAVA", "java"))
    return base + [f"-Xms{mem}", f"-Xmx{mem}", *flags, "-jar", "server.jar", "--nogui"]


def lock_volume(data: Path):
    """Hold an exclusive lock on the volume for as long as this process runs.

    Two servers on one volume (e.g. a second container from `docker compose run`) would
    write the same worlds and player files. Returns the open lock file; keep a reference.
    """
    data.mkdir(parents=True, exist_ok=True)
    f = open(data / ".worldspec.lock", "w")
    try:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise SystemExit(f"[worldspec] another server is already running on {data} (a second container "
                         "on the same volume?). To send console commands to it, use "
                         "`docker compose exec mc python3 /papermc/spec/worldspec-run.py console ...`; "
                         "`docker compose run` starts a new container.")
    f.write(f"{os.getpid()}\n")
    f.flush()
    return f


def run(plan, spec=SPEC, server=SERVER, data=DATA, env=None):
    env = dict(os.environ if env is None else env)
    volume_lock = lock_volume(data)  # noqa: F841 (held until the process exits)
    READY.unlink(missing_ok=True)
    cmds, password, relocate = prepare(plan, spec, server, data, env)
    proc = subprocess.Popen(java_command(plan, env), cwd=server, env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
    state = {"stopping": False, "failed": 0}

    def stop(*_):
        if state["stopping"] or proc.poll() is not None:
            return
        state["stopping"] = True
        log("stopping server")
        try:
            proc.stdin.write("stop\n")
            proc.stdin.flush()
        except (BrokenPipeError, ValueError):
            pass

        def killer():
            try:
                proc.wait(STOP_TIMEOUT)
            except subprocess.TimeoutExpired:
                log(f"server did not stop within {STOP_TIMEOUT}s, killing it")
                proc.kill()

        threading.Thread(target=killer, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    def after_start():
        if plan.get("recopy"):  # plugins that rewrote these files on enable reload them from a command
            _copy_files(spec / "files", server, env, only=plan["recopy"])
            log(f"copied again: {', '.join(plan['recopy'])}")
        state["failed"] = run_commands(cmds, password, plan, relocate) if cmds else 0
        if state["failed"] and plan.get("onError", "fail") == "fail":
            log(f"{state['failed']} startup command(s) failed; stopping (onError: fail)")
            stop()
            return
        READY.write_text("ready\n")
        log(f"ready ({len(cmds)} startup commands, {state['failed']} failed)")

    def forward_stdin():
        """Lines typed into the container (docker attach) go to the server console."""
        try:
            for typed in sys.stdin:
                if typed.strip() == "stop":
                    stop()
                    return
                proc.stdin.write(typed)
                proc.stdin.flush()
        except (OSError, ValueError):
            return  # no usable stdin (e.g. a closed pipe)
        # stdin ended at once: the container was started without an open stdin, so
        # `docker attach` shows the console but typed lines go nowhere
        log("console input is not connected; set stdin_open: true and tty: true on the service "
            "to type commands after docker attach (or use: worldspec-run.py console)")

    if env.get("WORLDSPEC_STDIN", "1") != "0":
        threading.Thread(target=forward_stdin, daemon=True).start()

    started = False
    for line in proc.stdout:
        sys.stdout.write(line)
        sys.stdout.flush()
        if not started and DONE.search(line):
            started = True
            threading.Thread(target=after_start, daemon=True).start()
    code = proc.wait()
    READY.unlink(missing_ok=True)
    if state["failed"] and plan.get("onError", "fail") == "fail":
        return 1
    return code


# ------------------------------------------------------------------ console

def _connect_rcon(server: Path) -> "Rcon":
    props = {}
    for line in (server / "server.properties").read_text(encoding="utf-8").splitlines():
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            props[k.strip()] = v.strip()
    return Rcon("127.0.0.1", int(props.get("rcon.port", RCON_PORT)), props["rcon.password"])


def console(args, server=SERVER, out=print, wait=120):
    """Send console commands over RCON, using the password of the server's current run.

    Right after a (re)start the server is not ready: wait up to `wait` seconds until the
    startup commands have run (the READY marker the healthcheck uses). RCON already answers
    before that, but commands sent then can come back empty. Re-read server.properties on
    each try, since every start writes a new password.
    """
    deadline = time.monotonic() + wait
    told = False
    while True:
        try:
            if not READY.exists():
                raise OSError("not ready")
            rcon = _connect_rcon(server)
            break
        except (OSError, KeyError):  # not ready, no server.properties, or RCON not listening
            if time.monotonic() >= deadline:
                print(f"[worldspec] the server was not ready within {wait} s. Is it running? "
                      "Check `docker compose ps` and `docker compose logs mc`.", file=sys.stderr)
                return 1
            if not told:
                print("[worldspec] the server is still starting; waiting for it...", file=sys.stderr)
                told = True
            time.sleep(2)
    try:
        if args:
            out(_clean(rcon.command(" ".join(args))))
            return 0
        while True:
            try:
                cmd = input("> ").strip()
            except EOFError:
                return 0
            if cmd:
                out(_clean(rcon.command(cmd.lstrip("/"))))
    finally:
        rcon.close()


# ------------------------------------------------------------------ audit

def audit(plan, spec=SPEC, server=SERVER):
    """Files in plugin folders that are neither from the spec nor in a kept folder."""
    plugins = server / "plugins"
    provided = set()
    if (spec / "files" / "plugins").is_dir():
        provided = {p.relative_to(spec / "files" / "plugins") for p in (spec / "files" / "plugins").rglob("*")
                    if p.is_file()}
    report = {}
    for folder in sorted(p for p in plugins.iterdir() if p.is_dir() and not p.is_symlink()):
        counts = {}
        for path in sorted(folder.rglob("*")):
            rel = path.relative_to(plugins)
            if any((plugins / Path(*rel.parts[:i])).is_symlink() for i in range(1, len(rel.parts) + 1)):
                continue  # inside a kept folder
            if path.is_file() and rel not in provided:
                parts = rel.relative_to(folder.name).parts
                key = parts[0] + ("/" if len(parts) > 1 else "")  # group files by top-level folder
                counts[key] = counts.get(key, 0) + 1
        if counts:
            report[folder.name] = [f"{k} ({n} file{'s' if n != 1 else ''})" if k.endswith("/") else k
                                   for k, n in sorted(counts.items())]
    return report


COMMANDS = ("console", "prepare", "audit")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] not in COMMANDS:
        # e.g. `docker compose run mc python3 .../worldspec-run.py console ...`: the image's
        # entrypoint already is worldspec-run.py, so the arguments arrive as "python3 ...".
        # Never fall back to starting a second server.
        print(f"[worldspec] unknown arguments: {' '.join(argv)}\n"
              f"  commands: {', '.join(COMMANDS)}; no arguments starts the server.\n"
              "  To reach the running server, use `docker compose exec` (`docker compose run` starts a "
              "new container):\n"
              "    docker compose exec mc python3 /papermc/spec/worldspec-run.py console mv list",
              file=sys.stderr)
        return 2
    if argv[:1] == ["console"]:
        return console(argv[1:])
    plan = load_plan()
    if argv[:1] == ["prepare"]:
        cmds, _, _ = prepare(plan)
        log(f"prepared {SERVER}; {len(cmds)} commands would run")
        return 0
    if argv[:1] == ["audit"]:
        report = audit(plan)
        if not report:
            print("Nothing outside the spec and kept folders.")
        for folder, files in report.items():
            print(f"{folder}/  (lost on restart)")
            for f in files:
                print(f"  {f}")
        return 0
    return run(plan)


if __name__ == "__main__":
    sys.exit(main())
