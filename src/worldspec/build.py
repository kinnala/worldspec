"""`worldspec build`: spec + lock -> a self-contained folder ready for `docker build`."""

from __future__ import annotations

import json
import shutil
import zipfile
from importlib import resources
from pathlib import Path

import yaml

from . import API_VERSION, bake, commands, configmerge, maps
from .errors import BuildError, SpecError
from .lock import paper_key, read_lock, require_fresh
from .sources import Cache, Http
from .spec import load_project, version_tuple

# Player state inside the default world's level folder, kept on the volume.
PLAYER_DATA = {
    "dimensions": ["players", "data"],  # 26.1+: players/{data,advancements,stats}; data/ = scoreboards etc.
    "legacy": ["playerdata", "advancements", "stats"],
}
# Server-wide player state in the server folder, kept on the volume.
SERVER_STATE = ["ops.json", "whitelist.json", "banned-players.json", "banned-ips.json", "usercache.json"]


def world_path(server, world) -> str:
    """Where a world's folder sits in the server folder at runtime."""
    level = f"worlds/{server.default_world}"
    if server.layout == "dimensions":
        dim = "overworld" if world.name == server.default_world else world.name
        return f"{level}/dimensions/minecraft/{dim}"
    return level if world.name == server.default_world else f"worlds/{world.name}"
FAIL_PATTERNS = [  # Multiverse 5 replies "Error: ..." / "Failed to set ..." plus a usage line
    "Error:",
    "already exists",
    "Failed to ",
    "Usage:",
    "Unknown or incomplete command",
    "Unknown command",
    "Incorrect argument for command",
    "An unexpected error occurred",
    "An internal error occurred",
]
LEVEL_TYPES = {"normal": "minecraft\\:normal", "flat": "minecraft\\:flat",
               "amplified": "minecraft\\:amplified", "large_biomes": "minecraft\\:large_biomes"}


def java_version(server):
    if server.data.get("java"):
        return server.data["java"]
    return 25 if version_tuple(server.minecraft) >= (26,) else 21


def plugin_name(jar: Path):
    """The plugin's name from plugin.yml / paper-plugin.yml: Paper names its data folder after it."""
    try:
        with zipfile.ZipFile(jar) as z:
            for meta in ("paper-plugin.yml", "plugin.yml"):
                if meta in z.namelist():
                    data = yaml.safe_load(z.read(meta)) or {}
                    if data.get("name"):
                        return str(data["name"])
    except zipfile.BadZipFile:
        pass
    return None


def build(server_file, out, *, root=None, offline=False, baker_jar=None, accept_eula=False,
          java="java", http=None, log=print) -> dict:
    project = load_project(server_file, root)
    root = project.root
    lock = read_lock(root)
    require_fresh(project, lock)
    if http is None and not offline:
        http = Http()
    if offline:
        http = None
    cache = Cache(root / ".worldspec-cache")
    out = Path(out)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    server = project.server

    # Paper
    paper = lock["paper"][paper_key(server.minecraft, server.paper_build)]
    server_jar = cache.fetch(paper, http, root)
    shutil.copy(server_jar, out / "server.jar")
    log(f"paper {server.minecraft} build {server.paper_build}")

    # Plugins
    (out / "plugins").mkdir()
    plugins_info = {}
    fetched = {}
    for pid in sorted(set(project.plugins) | set(project.bake_plugins)):
        entry = lock["plugins"][pid]
        fetched[pid] = (cache.fetch(entry, http, root), entry["filename"])
    for pid in project.plugins:
        path, filename = fetched[pid]
        shutil.copy(path, out / "plugins" / filename)
        cat = project.catalog[pid]
        folder = cat.get("folder") or plugin_name(path) or pid
        plugins_info[pid] = {
            "version": lock["plugins"][pid]["version"],
            "file": filename,
            "folder": folder,
            "keep": cat.get("keep", []),
            "state": cat.get("state", "files" if cat.get("keep") else "none"),
        }
        log(f"plugin {pid} {plugins_info[pid]['version']}")

    # Maps
    staging = cache.dir / "staging"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir()
    prepared = {}
    for w in project.worlds:
        dest = staging / w.name
        prepared[w.name] = dest if maps.prepare(w, project, dest, cache, http, log) else None

    # Builds
    to_bake = project.needs_bake
    if to_bake:
        jars = {fetched[pid][1]: fetched[pid][0] for pid in project.bake_plugins}
        baked = bake.run(project, to_bake, server_jar=server_jar, plugin_jars=jars, prepared=prepared,
                         baker_jar=Path(baker_jar) if baker_jar else None, cache_dir=cache.dir, java=java,
                         accept_eula=accept_eula, log=log)
        prepared.update(baked)

    worlds_plan, folders = [], {}
    for w in project.worlds:
        folder = None
        if prepared.get(w.name):
            sub = "worlds" if w.lifecycle == "rebuilt" else "seeds"
            folder = f"{sub}/{w.name}"
            shutil.copytree(prepared[w.name], out / folder)
        folders[w.name] = folder is not None
        worlds_plan.append({
            "name": w.name, "group": w.group, "environment": w.environment, "lifecycle": w.lifecycle,
            "folder": folder, "path": world_path(server, w), "specHash": w.spec_hash(root),
        })
    shutil.rmtree(staging, ignore_errors=True)

    # Config files
    inv_folder = plugins_info.get("multiverse-inventories", {}).get("folder", "Multiverse-Inventories")
    for target, content in config_files(project, inv_folder).items():
        dst = out / "files" / target
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(content)
    dw = project.world(server.default_world)

    # server.properties
    (out / "server.properties").write_text(server_properties(project))

    # Plan
    plan = {
        "apiVersion": API_VERSION,
        "server": server.name,
        "minecraft": server.minecraft,
        "paperBuild": server.paper_build,
        "java": java_version(server),
        "jvm": {"memory": "4G", "flags": [], **(server.data.get("jvm") or {})},
        "defaultWorld": dw.name,
        "layout": server.layout,
        "level": f"worlds/{dw.name}",
        "playerData": server.data.get("playerData", PLAYER_DATA[server.layout]),
        "serverState": SERVER_STATE,
        "worlds": worlds_plan,
        "plugins": plugins_info,
        "commands": commands.generate(project, folders),
        "recopy": configmerge.recopy_targets(configmerge.collect(project)),
        "relocate": {k: commands.templates_for(server)[k] for k in ("unload", "load")},
        "onError": server.data.get("onError", "fail"),
        "failPatterns": FAIL_PATTERNS,
    }
    (out / "plan.json").write_text(json.dumps(plan, indent=2) + "\n")

    # Runtime + Dockerfile
    runtime = resources.files("worldspec.runtime").joinpath("worldspec_run.py").read_text(encoding="utf-8")
    (out / "worldspec-run.py").write_text(runtime, encoding="utf-8")
    (out / "Dockerfile").write_text(DOCKERFILE.format(java=plan["java"]))
    (out / ".dockerignore").write_text("Dockerfile\n.dockerignore\n")
    log(f"built {out} ({len(project.worlds)} worlds, {len(plugins_info)} plugins, "
        f"{len(plan['commands'])} startup commands)")
    return plan


def config_files(project, inv_folder="Multiverse-Inventories") -> dict:
    """The merged config files a build ships, as {path in the server folder: bytes}."""
    server = project.server
    frags = configmerge.collect(project)
    defaults = {"bukkit.yml": {"settings": {"world-container": "worlds", "allow-end": False}}}
    if server.layout == "dimensions":  # 26.x moved the Nether switch out of server.properties
        defaults["config/paper-global.yml"] = {"misc": {"enable-nether": False}}
    dw = project.world(server.default_world)
    if dw.generator:
        defaults["bukkit.yml"]["worlds"] = {dw.name: {"generator": dw.generator}}
    inv = commands.inventories_fragment(project)
    if inv:
        frags.append(configmerge.Fragment(f"plugins/{inv_folder}/groups.yml", "yaml", "generated: inventories",
                                          data=inv))
    merged = configmerge.merge_all(frags, defaults)
    bukkit = yaml.safe_load(merged["bukkit.yml"]) or {}
    if (bukkit.get("settings") or {}).get("world-container") != "worlds":
        raise SpecError("bukkit.yml: settings.world-container must be 'worlds'")
    return merged


def server_properties(project) -> str:
    server = project.server
    dw = project.world(server.default_world)
    props = {"allow-nether": "false", "online-mode": "true"}
    props.update({k: _prop(v) for k, v in (server.data.get("serverProperties") or {}).items()})
    props["level-name"] = dw.name  # relative to bukkit.yml world-container (worlds/)
    if dw.map["source"] in ("vanilla", "generator") and dw.seed is not None:
        props["level-seed"] = str(dw.seed)
    if dw.map["source"] == "vanilla" and dw.map.get("type"):
        props["level-type"] = LEVEL_TYPES[dw.map["type"]]
    for k in ("enable-rcon", "rcon.port", "rcon.password"):
        props.pop(k, None)  # set by the runtime with a fresh password each start
    return "".join(f"{k}={v}\n" for k, v in sorted(props.items()))


def ships_folder(world) -> bool:
    """Whether a build ships a prepared folder for the world (else Minecraft generates it)."""
    return world.map["source"] not in ("vanilla", "generator") or bool(world.builds)


def _prop(v):
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


DOCKERFILE = """\
# Generated by worldspec. Build with: docker build -t my-server .
# Recent Ubuntu-based images ship a user "ubuntu" with UID 1000; it is replaced by "minecraft".
FROM eclipse-temurin:{java}-jre
RUN apt-get update && apt-get install -y --no-install-recommends python3 \\
 && rm -rf /var/lib/apt/lists/* \\
 && if getent passwd 1000 >/dev/null; then userdel "$(getent passwd 1000 | cut -d: -f1)"; fi \\
 && useradd --uid 1000 --create-home minecraft \\
 && mkdir -p /papermc/server /data && chown -R minecraft /papermc /data
COPY --chown=minecraft . /papermc/spec
USER minecraft
VOLUME /data
EXPOSE 25565
STOPSIGNAL SIGTERM
HEALTHCHECK --interval=10s --start-period=300s CMD test -f /tmp/worldspec-ready
ENTRYPOINT ["python3", "/papermc/spec/worldspec-run.py"]
"""
