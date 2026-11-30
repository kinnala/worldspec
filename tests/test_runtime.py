import json
import os
import socket
import sys

import pytest

from conftest import TESTS
from test_build import do_build, do_lock
from worldspec.runtime import worldspec_run as rt


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def built(example, http, tmp_path):
    do_lock(example, http)
    do_build(example, http, tmp_path)
    return tmp_path / "out"


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(rt, "RCON_PORT", free_port())
    monkeypatch.setattr(rt, "READY", tmp_path / "ready")
    log = tmp_path / "commands.log"
    return {
        "EULA": "true", "DB_HOST": "db", "DB_PASSWORD": "s3cret", "FAKE_LOG": str(log),
        "WORLDSPEC_JAVA": f"{sys.executable} {TESTS / 'fake_paper.py'}", "PATH": os.environ["PATH"],
    }


def commands(tmp_path):
    return (tmp_path / "commands.log").read_text().splitlines()


def test_prepare_layout(built, tmp_path, env):
    server, data = tmp_path / "server", tmp_path / "data"
    plan = rt.load_plan(built)
    (server / "plugins" / "LuckPerms").mkdir(parents=True)
    (server / "plugins" / "LuckPerms" / "stale.yml").write_text("old")  # wiped every start
    cmds, password, relocate = rt.prepare(plan, built, server, data, env)

    assert not (server / "plugins/LuckPerms/stale.yml").exists()
    inv = server / "plugins/Multiverse-Inventories"
    assert (inv / "groups").resolve() == (data / "plugins/Multiverse-Inventories/groups").resolve()
    assert (inv / "players").is_symlink() and (server / "plugins/LuckPerms/libs").is_symlink()
    assert "password: s3cret" in (server / "plugins/LuckPerms/config.yml").read_text()
    for d in ("players", "data"):  # 26.x: player state lives in the level folder
        assert (server / "worlds/hub" / d).resolve() == (data / "player" / d).resolve()
    dims = server / "worlds/hub/dimensions/minecraft"
    assert (dims / "overworld/pasted.txt").exists()  # rebuilt default world copied from the image
    assert (dims / "pvp_lobby/region").is_dir()
    assert not (dims / "smp").exists() and set(relocate) == {"smp", "smp_nether", "smp_end"}
    for f in ("ops.json", "banned-players.json", "whitelist.json"):
        assert (server / f).resolve() == (data / "server" / f).resolve()
        assert (data / "server" / f).read_text() == "[]\n"
    props = (server / "server.properties").read_text()
    assert f"rcon.password={password}" in props and "enable-rcon=true" in props
    names = [c["cmd"] for c in cmds]
    assert "mv create smp normal -s worldspec -t normal" in names  # smp missing -> create
    assert "mv import smp normal" not in names


def test_eula_required(built, tmp_path, env):
    env["EULA"] = "false"
    with pytest.raises(SystemExit, match="EULA"):
        rt.prepare(rt.load_plan(built), built, tmp_path / "server", tmp_path / "data", env)


def test_missing_env_var(built, tmp_path, env):
    del env["DB_PASSWORD"]
    with pytest.raises(SystemExit, match="DB_PASSWORD"):
        rt.prepare(rt.load_plan(built), built, tmp_path / "server", tmp_path / "data", env)


def test_run_end_to_end(built, tmp_path, env, capsys):
    server, data = tmp_path / "server", tmp_path / "data"
    plan = rt.load_plan(built)
    code = rt.run(plan, built, server, data, env)
    out = capsys.readouterr().out
    assert code == 0, out
    assert "Done (1.234s)!" in out and "[worldspec] ready (" in out
    first = commands(tmp_path)
    assert first[0] == "mv import pvp_lobby normal -g VoidGen"
    assert "mv create smp normal -s worldspec -t normal" in first
    assert first[-1] == "say worldspec: startup commands finished"
    assert (data / "worlds/smp/region").is_dir()  # created, then moved to the volume
    dims = server / "worlds/hub/dimensions/minecraft"
    assert (dims / "smp").is_symlink() and (dims / "smp").resolve() == (data / "worlds/smp").resolve()
    assert json.loads((data / "worlds/smp/.worldspec.json").read_text())["specHash"]
    assert first.index("mv create smp normal -s worldspec -t normal") + 2 == first.index("mv load smp")
    assert "gpreload sees creative" in first  # recopy: the config rewritten on enable was put back
    assert "copied again: plugins/GriefPreventionData/config.yml" in out

    # Player state survives; everything else is rebuilt
    (server / "worlds/hub/players/abc.dat").write_text("inventory")
    (server / "plugins/Multiverse-Inventories/groups/abc.json").write_text("inventory")
    (server / "banned-players.json").write_text('[{"name": "griefer"}]')
    lobby = server / "worlds/hub/dimensions/minecraft/pvp_lobby"
    (lobby / "griefed.txt").write_text("x")
    (tmp_path / "commands.log").unlink()
    assert rt.run(plan, built, server, data, env) == 0
    second = commands(tmp_path)
    assert "mv import smp normal" in second and "mv create smp normal -s worldspec -t normal" not in second
    assert (server / "worlds/hub/players/abc.dat").read_text() == "inventory"
    assert (server / "plugins/Multiverse-Inventories/groups/abc.json").read_text() == "inventory"
    assert "griefer" in (server / "banned-players.json").read_text()
    assert not (lobby / "griefed.txt").exists()


def test_failed_command_stops_server(built, tmp_path, env, capsys):
    plan = rt.load_plan(built)
    plan["commands"].insert(0, {"cmd": "bad command", "origin": "test", "when": "always"})
    code = rt.run(plan, built, tmp_path / "server", tmp_path / "data", env)
    out = capsys.readouterr().out
    assert code == 1
    assert "FAILED > bad command" in out and "stopping (onError: fail)" in out

    plan["onError"] = "warn"
    assert rt.run(plan, built, tmp_path / "server", tmp_path / "data", env) == 0


def test_drift_warning(built, tmp_path, env, capsys):
    plan = rt.load_plan(built)
    rt.prepare(plan, built, tmp_path / "server", tmp_path / "data", env)
    (tmp_path / "data/worlds/smp/region").mkdir(parents=True)
    (tmp_path / "data/worlds/smp/.worldspec.json").write_text(json.dumps({"specHash": "old"}))
    next(w for w in plan["worlds"] if w["name"] == "smp")["specHash"] = "changed"
    rt.prepare(plan, built, tmp_path / "server", tmp_path / "data", env)
    assert "WARNING: world smp: map/builds changed" in capsys.readouterr().out


def test_audit(built, tmp_path, env):
    server = tmp_path / "server"
    plan = rt.load_plan(built)
    rt.prepare(plan, built, server, tmp_path / "data", env)
    (server / "plugins/Multiverse-Inventories/players/kept.json").write_text("x")
    (server / "plugins/Multiverse-Inventories/config.yml").write_text("x")
    (server / "plugins/Shopkeepers/data").mkdir(parents=True)
    (server / "plugins/Shopkeepers/data/save.yml").write_text("shops")
    report = rt.audit(plan, built, server)
    assert report == {"Multiverse-Inventories": ["config.yml"], "Shopkeepers": ["data/ (1 file)"]}


def test_legacy_layout(example, http, tmp_path, env, monkeypatch):
    """Before Minecraft 26.1 every world is its own folder and player data sits in the default world."""
    from conftest import edit_yaml
    edit_yaml(example / "servers/main.yaml", lambda d: d["paper"].update(minecraft="1.21.8"))
    monkeypatch.setenv("FAKE_LEGACY", "1")
    do_lock(example, http)
    plan = do_build(example, http, tmp_path)
    assert plan["layout"] == "legacy" and plan["playerData"] == ["playerdata", "advancements", "stats"]
    server, data = tmp_path / "server", tmp_path / "data"
    cmds, _, relocate = rt.prepare(plan, tmp_path / "out", server, data, env)
    assert (server / "worlds/hub/pasted.txt").exists()
    assert (server / "worlds/pvp_lobby/region").is_dir()
    assert relocate["smp"][0] == server / "worlds/smp"
    assert (server / "worlds/hub/playerdata").resolve() == (data / "player/playerdata").resolve()
    assert not (server / "config/paper-global.yml").exists()


def test_console_and_stdin(built, tmp_path, env):
    import subprocess
    import time
    server = tmp_path / "server"
    rt.prepare(rt.load_plan(built), built, server, tmp_path / "data", env)
    proc = subprocess.Popen([sys.executable, str(TESTS / "fake_paper.py")], cwd=server, env=env,
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    try:
        time.sleep(1)
        rt.READY.write_text("ready\n")  # what run() writes once the startup commands are done
        replies = []
        assert rt.console(["say", "hello"], server, out=replies.append) == 0
        assert replies == ["ok"]
        assert commands(tmp_path) == ["say hello"]
    finally:
        proc.kill()
        proc.wait()


def test_unknown_arguments_never_start_a_server(capsys):
    # `docker compose run mc python3 /papermc/spec/worldspec-run.py console mv list` arrives
    # as these arguments, because the image's entrypoint already is worldspec-run.py
    assert rt.main(["python3", "/papermc/spec/worldspec-run.py", "console", "mv", "list"]) == 2
    err = capsys.readouterr().err
    assert "unknown arguments" in err and "docker compose exec" in err


def test_second_server_on_the_same_volume_is_refused(built, tmp_path, env):
    data = tmp_path / "data"
    held = rt.lock_volume(data)  # a server already running on this volume
    try:
        with pytest.raises(SystemExit, match="another server is already running"):
            rt.run(rt.load_plan(built), built, tmp_path / "server", data, env)
        assert not (tmp_path / "server").exists()  # refused before touching the server folder
    finally:
        held.close()
    lock = rt.lock_volume(data)  # free again once the first one is gone
    lock.close()


def test_console_waits_for_a_starting_server(built, tmp_path, env, capsys):
    import subprocess
    import threading
    server = tmp_path / "server"
    rt.prepare(rt.load_plan(built), built, server, tmp_path / "data", env)
    procs = []
    def start():  # the server comes up, then finishes its startup commands, after the command was typed
        procs.append(subprocess.Popen([sys.executable, str(TESTS / "fake_paper.py")], cwd=server, env=env,
                                      stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True))
        time.sleep(1)
        rt.READY.write_text("ready\n")
    import time
    starter = threading.Timer(2, start)
    starter.start()
    try:
        replies = []
        assert rt.console(["mv", "list"], server, out=replies.append, wait=30) == 0
        assert replies == ["ok"]
        assert "still starting" in capsys.readouterr().err
    finally:
        starter.cancel()
        for p in procs:
            p.kill()
            p.wait()


def test_console_gives_up_when_nothing_answers(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(rt, "READY", tmp_path / "ready")
    assert rt.console(["mv", "list"], tmp_path / "no-server", wait=1) == 1
    assert "was not ready" in capsys.readouterr().err
