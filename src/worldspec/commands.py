"""Generating the ordered startup command list.

Multiverse command syntax changes between releases, so every generated command comes
from a template. Override any of them under `commandTemplates:` in the server manifest.
"""

from __future__ import annotations

import re

# Checked against Multiverse-Core 5.8.2 / NetherPortals 5.1.0 on Paper 26.3.
DEFAULT_TEMPLATES = {
    "import": "mv import {world} {environment}{generatorFlag}",
    "create": "mv create {world} {environment}{seedFlag}{typeFlag}{generatorFlag}",
    "generatorFlag": " -g {generator}",
    "seedFlag": " -s {seed}",
    "typeFlag": " -t {type}",
    "modify": "mv modify {world} set {property} {value}",
    "setspawn": "mv setspawn {world}:{x},{y},{z},{yaw},{pitch}",
    "gamerule": "mv gamerule set {rule} {value} {world}",
    "portal": "mvnp link {kind} {from} {to}",
    "unload": "mv unload {world}",
    "load": "mv load {world}",
}

MV_ENVIRONMENT = {"normal": "normal", "nether": "nether", "end": "the_end"}

PLACEHOLDER = re.compile(r"\{(world|group|server|spawn\.x|spawn\.y|spawn\.z|spawn\.yaw|spawn\.pitch)\}")


def fmt(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, str) and (" " in value or value == ""):
        return '"' + value.replace('"', '\\"') + '"'
    return str(value)


def templates_for(server) -> dict:
    t = dict(DEFAULT_TEMPLATES)
    t.update(server.data.get("commandTemplates", {}))
    return t


def _render(template: str, **values) -> str:
    return template.format(**{k: fmt(v) if k not in ("generatorFlag", "seedFlag", "typeFlag") else v
                              for k, v in values.items()})


def substitute(cmd: str, ctx: dict) -> str:
    return PLACEHOLDER.sub(lambda m: fmt(ctx[m.group(1)]) if m.group(1) in ctx else m.group(0), cmd)


def world_ctx(project, world):
    ctx = {"world": world.name, "group": world.group, "server": project.server.name}
    spawn = (world.data.get("multiverse") or {}).get("spawn")
    if spawn:
        for k in ("x", "y", "z", "yaw", "pitch"):
            ctx[f"spawn.{k}"] = spawn.get(k, 0)
    return ctx


def load_commands(project, world, has_folder: bool, t: dict) -> list:
    """How Multiverse learns about a world. Returns (cmd, when) pairs."""
    if world.name == project.server.default_world:
        return []  # Paper loads the default world itself (level-name)
    gen = world.generator
    flags = {
        "generatorFlag": _render(t["generatorFlag"], generator=gen) if gen else "",
        "seedFlag": _render(t["seedFlag"], seed=world.seed) if world.seed is not None else "",
        "typeFlag": (_render(t["typeFlag"], type=world.map["type"])
                     if world.map["source"] == "vanilla" and world.map.get("type") else ""),
    }
    env = MV_ENVIRONMENT[world.environment]
    imp = _render(t["import"], world=world.name, environment=env, **flags)
    create = _render(t["create"], world=world.name, environment=env, **flags)
    if has_folder:
        return [(imp, "always")]  # rebuilt worlds are copied; persistent ones are seeded if missing
    if world.lifecycle == "rebuilt":
        return [(create, "always")]  # folder is deleted every start
    return [(imp, f"if-present:{world.name}"), (create, f"if-missing:{world.name}")]


def settings_commands(world, t: dict) -> list:
    cmds = []
    mv = dict(world.data.get("multiverse") or {})
    spawn = mv.pop("spawn", None)
    for prop in sorted(mv):
        cmds.append(_render(t["modify"], world=world.name, property=prop, value=mv[prop]))
    if spawn:
        cmds.append(_render(t["setspawn"], world=world.name, x=spawn["x"], y=spawn["y"], z=spawn["z"],
                            yaw=spawn.get("yaw", 0), pitch=spawn.get("pitch", 0)))
    rules = world.data.get("gamerules") or {}
    for rule in sorted(rules):
        cmds.append(_render(t["gamerule"], rule=rule, value=rules[rule], world=world.name))
    return cmds


def generate(project, folders: dict) -> list:
    """Ordered command list for plan.json. `folders`: world name -> True if a folder ships in the image."""
    t = templates_for(project.server)
    out = []

    def add(cmd, origin, when="always"):
        out.append({"cmd": cmd, "origin": origin, "when": when})

    for w in project.worlds:
        for cmd, when in load_commands(project, w, folders.get(w.name, False), t):
            add(cmd, f"world/{w.name}", when)
    for w in project.worlds:
        for cmd in settings_commands(w, t):
            add(cmd, f"world/{w.name}")
    for g in project.groups:
        for kind, link in sorted((g.data.get("portals") or {}).items()):
            add(_render(t["portal"], kind=kind, **{"from": link["from"], "to": link["to"]}), f"group/{g.name}")
    for g in project.groups:
        ctx = {"group": g.name, "server": project.server.name}
        for cmd in g.data.get("commands", []):
            add(substitute(cmd, ctx), f"group/{g.name}")
    for w in project.worlds:
        ctx = world_ctx(project, w)
        for cmd in w.data.get("commands", []):
            add(substitute(cmd, ctx), f"world/{w.name}")
    for cmd in project.server.data.get("commands", []):
        add(substitute(cmd, {"server": project.server.name}), f"server/{project.server.name}")
    return out


def inventories_fragment(project):
    """Multiverse-Inventories groups, as a generated config fragment (groups.yml)."""
    groups = {}
    for g in project.groups:
        inv = g.data.get("inventories")
        if inv:
            groups[g.name] = {"worlds": list(g.worlds), "shares": list(inv["share"])}
    return {"groups": groups} if groups else None
