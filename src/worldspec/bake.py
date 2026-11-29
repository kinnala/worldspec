"""Pasting builds with a throwaway Paper server.

The server runs WorldEdit plus the WorldspecBaker helper plugin (see baker/). The helper
creates or loads each world, pastes the schematics through the WorldEdit API, saves and
shuts the server down. Paper writes the region files, so worldspec never depends on a
particular Minecraft version's world format.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import socket
import subprocess
from pathlib import Path

import yaml

from .errors import BuildError
from .maps import strip
from .spec import hash_file, hash_path

BAKE_LEVEL = "_worldspec_bake"


def world_dir(server_dir: Path, layout: str, name: str) -> Path:
    """Where Paper keeps a plugin-created world called `name`."""
    if layout == "dimensions":  # 26.1+: inside the main level folder
        return server_dir / "worlds" / BAKE_LEVEL / "dimensions" / "minecraft" / name
    return server_dir / "worlds" / name


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def bake_key(project, worlds, jars: dict, prepared: dict, baker_jar: Path) -> str:
    h = hashlib.sha256()
    h.update(project.server.minecraft.encode())
    for name in sorted(jars):
        h.update(name.encode() + hash_file(jars[name]).encode())
    h.update(hash_file(baker_jar).encode())
    for w in worlds:
        h.update(w.spec_hash(project.root).encode())
        if prepared.get(w.name):
            h.update(hash_path(prepared[w.name]).encode())
    return h.hexdigest()[:24]


def run(project, worlds, *, server_jar: Path, plugin_jars: dict, prepared: dict, baker_jar: Path,
        cache_dir: Path, java="java", accept_eula=False, timeout=900, log=print) -> dict:
    """Bake `worlds`; returns {world name: baked folder}. `prepared`: name -> starting folder or None."""
    if not accept_eula:
        raise BuildError("pasting builds runs a Paper server, which requires accepting the Minecraft EULA "
                         "(https://aka.ms/MinecraftEULA): pass --accept-eula")
    if not baker_jar or not Path(baker_jar).exists():
        raise BuildError("pasting builds needs the WorldspecBaker plugin jar: build baker/ with Gradle "
                         "and pass --baker-jar baker/build/libs/worldspec-baker.jar")
    key = bake_key(project, worlds, plugin_jars, prepared, Path(baker_jar))
    done = cache_dir / "bakes" / key
    if (done / ".done").exists():
        log(f"builds: cached bake ({key[:8]})")
        return {w.name: done / "worlds" / w.name for w in worlds}

    # Kept after the run (and wiped before the next) so a failed bake can be inspected.
    srv = cache_dir / "bake-server"
    if srv.exists():
        shutil.rmtree(srv)
    srv.mkdir(parents=True)
    if True:
        shutil.copy(server_jar, srv / "server.jar")
        (srv / "eula.txt").write_text("eula=true\n")
        props = {
            "level-name": BAKE_LEVEL, "online-mode": "false", "server-port": str(_free_port()),
            "server-ip": "127.0.0.1", "allow-nether": "false", "enable-rcon": "false",
            "spawn-protection": "0", "max-players": "1", "enable-query": "false",
        }
        (srv / "server.properties").write_text("".join(f"{k}={v}\n" for k, v in props.items()))
        bukkit = {"settings": {"world-container": "worlds", "allow-end": False}}
        (srv / "bukkit.yml").write_text(yaml.safe_dump(bukkit))
        (srv / "config").mkdir()
        (srv / "config" / "paper-global.yml").write_text(yaml.safe_dump({"misc": {"enable-nether": False}}))
        layout = project.server.layout
        plugins = srv / "plugins"
        (plugins / "WorldspecBaker").mkdir(parents=True)
        shutil.copy(baker_jar, plugins / "worldspec-baker.jar")
        for name, jar in plugin_jars.items():
            shutil.copy(jar, plugins / name)

        jobs = []
        for w in worlds:
            if prepared.get(w.name):
                shutil.copytree(prepared[w.name], world_dir(srv, layout, w.name))
            jobs.append({
                "name": w.name,
                "environment": w.environment,
                "generator": w.generator,
                "seed": None if w.seed is None else str(w.seed),
                "type": w.map.get("type") if w.map["source"] == "vanilla" else None,
                "builds": [{
                    "schematic": str((w.dir / b["schematic"]).resolve()),
                    "x": b["at"]["x"], "y": b["at"]["y"], "z": b["at"]["z"],
                    "rotate": b.get("rotate", 0),
                } for b in w.builds],
            })
        (plugins / "WorldspecBaker" / "bake.json").write_text(json.dumps({"worlds": jobs}, indent=2))

        log(f"builds: starting a throwaway Paper server to paste into {', '.join(w.name for w in worlds)}")
        logfile = cache_dir / "bake.log"
        with open(logfile, "w") as out:
            try:
                proc = subprocess.run([java, "-Xmx2G", "-jar", "server.jar", "--nogui"], cwd=srv,
                                      stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                      timeout=timeout)
            except FileNotFoundError:
                raise BuildError(f"'{java}' not found; pass --java with the path to a Java "
                                 f"{project.server.data.get('java', 21)}+ runtime")
            except subprocess.TimeoutExpired:
                raise BuildError(f"bake server did not finish within {timeout}s; see {logfile}")
        result_file = plugins / "WorldspecBaker" / "result.json"
        if not result_file.exists():
            raise BuildError(f"bake server exited ({proc.returncode}) without a result; see {logfile}")
        result = json.loads(result_file.read_text())
        if not result.get("ok"):
            raise BuildError("pasting builds failed:\n  " + "\n  ".join(result.get("errors", [])) +
                             f"\nsee {logfile}")

        if done.exists():
            shutil.rmtree(done)
        (done / "worlds").mkdir(parents=True)
        for w in worlds:
            dst = done / "worlds" / w.name
            shutil.copytree(world_dir(srv, layout, w.name), dst)
            strip(dst)
        (done / ".done").write_text(key)
    log(f"builds: pasted {sum(len(w.builds) for w in worlds)} schematic(s)")
    return {w.name: done / "worlds" / w.name for w in worlds}
