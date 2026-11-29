"""Loading spec files and resolving server -> groups -> worlds -> plugins."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

import jsonschema
import yaml

from . import schema
from .errors import Problems, SpecError

IMPLIED = {
    "always": "multiverse-core",
    "portals": "multiverse-netherportals",
    "inventories": "multiverse-inventories",
}
BUILD_TOOL = "worldedit"  # catalog id of WorldEdit, needed to bake builds


def load_yaml(path: Path):
    try:
        with open(path, encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
    except FileNotFoundError:
        raise SpecError(f"{path}: file not found")
    except yaml.YAMLError as exc:
        raise SpecError(f"{path}: invalid YAML: {exc}")
    return {} if data is None else data


def validate(data, kind: str, path: Path, problems: Problems):
    validator = jsonschema.Draft202012Validator(schema.ALL[kind])
    for err in sorted(validator.iter_errors(data), key=lambda e: list(e.path)):
        loc = "/".join(str(p) for p in err.path) or "(root)"
        problems.add(f"{path} [{loc}]", err.message)


def version_tuple(v: str):
    parts = []
    for p in str(v).split("."):
        digits = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


@dataclass
class World:
    name: str
    dir: Path
    data: dict
    group: str = ""

    @property
    def file(self):
        return self.dir / "world.yaml"

    @property
    def environment(self):
        return self.data.get("environment", "normal")

    @property
    def lifecycle(self):
        return self.data.get("lifecycle", "rebuilt")

    @property
    def map(self):
        return self.data["map"]

    @property
    def builds(self):
        return self.data.get("builds", [])

    @property
    def generator(self):
        """Generator id Multiverse/Bukkit should use for this world, if any."""
        if self.map["source"] == "generator":
            return self.map["id"]
        return self.data.get("generator")

    @property
    def seed(self):
        return self.map.get("seed")

    def spec_hash(self, root: Path) -> str:
        """Hash of everything that shapes the world's terrain: used for drift warnings."""
        h = hashlib.sha256()
        h.update(json.dumps({k: self.data.get(k) for k in ("environment", "map", "generator", "builds")},
                            sort_keys=True).encode())
        for path in self.terrain_inputs():
            h.update(str(path.relative_to(self.dir)).encode())
            h.update(hash_path(path).encode())
        return h.hexdigest()[:16]

    def terrain_inputs(self):
        paths = [self.dir / b["schematic"] for b in self.builds]
        m = self.map
        if m["source"] == "template" and "path" in m:
            paths.append(self.dir / m["path"])
        if m["source"] == "script":
            paths.extend(self.dir / p for p in m.get("inputs", []))
        return paths


@dataclass
class Group:
    name: str
    file: Path
    data: dict

    @property
    def worlds(self):
        return self.data["worlds"]

    @property
    def requires(self):
        return self.data.get("requires", [])


@dataclass
class Server:
    name: str
    file: Path
    data: dict

    @property
    def minecraft(self):
        return self.data["paper"]["minecraft"]

    @property
    def paper_build(self):
        return self.data["paper"]["build"]

    @property
    def default_world(self):
        return self.data["defaultWorld"]

    @property
    def layout(self):
        """'dimensions' (Minecraft 26.1+: every world inside the level folder) or 'legacy'."""
        return "dimensions" if version_tuple(self.minecraft) >= (26, 1) else "legacy"


@dataclass
class Project:
    root: Path
    server: Server
    groups: list  # dependency order: required groups first
    worlds: list  # in group order
    catalog: dict
    plugins: dict = field(default_factory=dict)  # id -> sorted neededBy labels (runtime set)
    bake_plugins: list = field(default_factory=list)  # ids needed by the throwaway bake server

    def world(self, name) -> World:
        for w in self.worlds:
            if w.name == name:
                return w
        raise KeyError(name)

    @property
    def needs_bake(self):
        return [w for w in self.worlds if w.builds]


def hash_path(path: Path) -> str:
    """Content hash of a file or a whole directory tree."""
    h = hashlib.sha256()
    if path.is_dir():
        for p in sorted(path.rglob("*")):
            if p.is_file():
                h.update(str(p.relative_to(path)).encode())
                h.update(hash_file(p).encode())
    elif path.exists():
        h.update(hash_file(path).encode())
    return h.hexdigest()


def hash_file(path: Path, algo="sha256") -> str:
    h = hashlib.new(algo)
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_root(server_file: Path) -> Path:
    """The repository root is the folder that contains servers/."""
    server_file = server_file.resolve()
    if server_file.parent.name == "servers":
        return server_file.parent.parent
    return server_file.parent


def load_catalog(root: Path, problems: Problems) -> dict:
    path = root / "plugins" / "catalog.yaml"
    data = load_yaml(path)
    validate(data, "catalog", path, problems)
    return data if isinstance(data, dict) else {}


def load_project(server_file, root=None) -> Project:
    server_file = Path(server_file)
    root = Path(root).resolve() if root else find_root(server_file)
    problems = Problems()

    sdata = load_yaml(server_file)
    validate(sdata, "server", server_file, problems)
    problems.raise_if_any()
    server = Server(sdata["name"], server_file, sdata)
    if server.name != server_file.stem:
        problems.add(server_file, f"name '{server.name}' must match the file name '{server_file.stem}'")

    catalog = load_catalog(root, problems)
    groups = _load_groups(root, server, problems)
    problems.raise_if_any()
    worlds = _load_worlds(root, groups, problems)
    problems.raise_if_any()

    project = Project(root, server, groups, worlds, catalog)
    _check_references(project, problems)
    problems.raise_if_any()
    _resolve_plugins(project, problems)
    problems.raise_if_any()
    return project


def _load_groups(root: Path, server: Server, problems: Problems):
    loaded: dict[str, Group] = {}
    order: list[Group] = []
    visiting: list[str] = []

    def visit(name, needed_by):
        if name in loaded:
            if name in visiting:
                cycle = " -> ".join(visiting[visiting.index(name):] + [name])
                problems.add(f"group/{name}", f"requires cycle: {cycle}")
            return
        path = root / "groups" / f"{name}.yaml"
        if not path.exists():
            problems.add(needed_by, f"unknown group '{name}' (expected {path})")
            return
        data = load_yaml(path)
        before = len(problems.items)
        validate(data, "group", path, problems)
        if len(problems.items) > before:
            return
        if data["name"] != name:
            problems.add(path, f"name '{data['name']}' must match the file name '{name}'")
        group = Group(name, path, data)
        loaded[name] = group
        visiting.append(name)
        for req in group.requires:
            visit(req, f"group/{name}")
        visiting.pop()
        order.append(group)

    for name in server.data["groups"]:
        visit(name, str(server.file))
    return order


def _load_worlds(root: Path, groups, problems: Problems):
    worlds: list[World] = []
    owner: dict[str, str] = {}
    for group in groups:
        for name in group.worlds:
            if name in owner:
                problems.add(f"group/{group.name}",
                             f"world '{name}' is already in group '{owner[name]}'; a world belongs to one group")
                continue
            owner[name] = group.name
            wdir = root / "worlds" / name
            path = wdir / "world.yaml"
            if not path.exists():
                problems.add(f"group/{group.name}", f"unknown world '{name}' (expected {path})")
                continue
            data = load_yaml(path)
            before = len(problems.items)
            validate(data, "world", path, problems)
            if len(problems.items) > before:
                continue
            if data["name"] != name:
                problems.add(path, f"name '{data['name']}' must match its folder name '{name}'")
            worlds.append(World(name, wdir, data, group.name))
    return worlds


def _check_files(entries, base: Path, where, problems):
    for i, f in enumerate(entries):
        if not (base / f["from"]).exists():
            problems.add(f"{where} [files/{i}]", f"file not found: {base / f['from']}")


def _check_references(project: Project, problems: Problems):
    server, root = project.server, project.root
    names = {w.name: w for w in project.worlds}

    dw = names.get(server.default_world)
    if dw is None:
        problems.add(server.file, f"defaultWorld '{server.default_world}' is not a world of any listed group")
    elif dw.environment != "normal":
        problems.add(server.file, f"defaultWorld '{dw.name}' must have environment 'normal'")
    _check_files(server.data.get("files", []), server.file.parent, server.file, problems)

    for group in project.groups:
        for kind, link in group.data.get("portals", {}).items():
            for end in ("from", "to"):
                if link[end] not in group.worlds:
                    problems.add(group.file, f"portals.{kind}.{end}: '{link[end]}' is not a world of this group")
            target = names.get(link["to"])
            if target is not None and target.environment != kind:
                problems.add(group.file,
                             f"portals.{kind}.to: '{target.name}' has environment '{target.environment}', expected '{kind}'")
        _check_files(group.data.get("files", []), group.file.parent, group.file, problems)

    for w in project.worlds:
        m = w.map
        if m["source"] == "template" and "path" in m and not (w.dir / m["path"]).exists():
            problems.add(w.file, f"map.path not found: {w.dir / m['path']}")
        if m["source"] == "script":
            for p in m.get("inputs", []):
                if not (w.dir / p).exists():
                    problems.add(w.file, f"map.inputs: not found: {w.dir / p}")
        if m["source"] == "generator" and w.data.get("generator"):
            problems.add(w.file, "use either map.id (source: generator) or the top-level generator, not both")
        if m.get("minecraft") and version_tuple(m["minecraft"]) > version_tuple(server.minecraft):
            problems.add(w.file, f"map was saved with Minecraft {m['minecraft']}, newer than the server's {server.minecraft}")
        for i, b in enumerate(w.builds):
            if not (w.dir / b["schematic"]).exists():
                problems.add(f"{w.file} [builds/{i}]", f"schematic not found: {w.dir / b['schematic']}")
        _check_files(w.data.get("files", []), w.dir, w.file, problems)
        if server.layout == "dimensions":
            for rule in w.data.get("gamerules") or {}:
                msg = gamerule_problem(rule)
                if msg:
                    problems.add(f"{w.file} [gamerules]", msg)


# Minecraft 26.1 renamed game rules to snake_case. Names below were read from a 26.3 server.
GAMERULES_26 = set("""
advance_time advance_weather allow_entering_nether_using_portals block_drops block_explosion_drop_decay
command_block_output command_blocks_work drowning_damage elytra_movement_check ender_pearls_vanish_on_death
entity_drops fall_damage fire_damage fire_spread_radius_around_player forgive_dead_players freeze_damage
global_sound_events immediate_respawn keep_inventory lava_source_conversion limited_crafting locator_bar
log_admin_commands max_block_modifications max_command_forks max_command_sequence_length max_entity_cramming
max_snow_accumulation_height mob_drops mob_explosion_drop_decay mob_griefing natural_health_regeneration
player_movement_check players_nether_portal_creative_delay players_nether_portal_default_delay
players_sleeping_percentage projectiles_can_break_blocks pvp raids random_tick_speed reduced_debug_info
respawn_radius send_command_feedback show_advancement_messages show_death_messages spawn_mobs spawn_monsters
spawn_patrols spawn_phantoms spawn_wandering_traders spawn_wardens spawner_blocks_work
spectators_generate_chunks spread_vines tnt_explodes tnt_explosion_drop_decay universal_anger
water_source_conversion
""".split())
RENAMED_GAMERULES = {
    "doDaylightCycle": "advance_time", "doWeatherCycle": "advance_weather", "doMobSpawning": "spawn_mobs",
    "keepInventory": "keep_inventory",
    "doTileDrops": "block_drops", "doEntityDrops": "entity_drops", "doMobLoot": "mob_drops",
    "mobGriefing": "mob_griefing", "naturalRegeneration": "natural_health_regeneration",
    "doImmediateRespawn": "immediate_respawn", "spawnRadius": "respawn_radius",
    "randomTickSpeed": "random_tick_speed", "doInsomnia": "spawn_phantoms", "doPatrolSpawning": "spawn_patrols",
    "doTraderSpawning": "spawn_wandering_traders", "doWardenSpawning": "spawn_wardens",
    "showDeathMessages": "show_death_messages", "announceAdvancements": "show_advancement_messages",
    "commandBlockOutput": "command_block_output", "sendCommandFeedback": "send_command_feedback",
    "fallDamage": "fall_damage", "fireDamage": "fire_damage", "drowningDamage": "drowning_damage",
    "freezeDamage": "freeze_damage", "maxEntityCramming": "max_entity_cramming",
    "playersSleepingPercentage": "players_sleeping_percentage",
    "reducedDebugInfo": "reduced_debug_info", "forgiveDeadPlayers": "forgive_dead_players",
    "universalAnger": "universal_anger", "spectatorsGenerateChunks": "spectators_generate_chunks",
}


def gamerule_problem(rule: str):
    name = rule.split(":", 1)[-1]
    if name in GAMERULES_26:
        return None
    if name in RENAMED_GAMERULES:
        return f"'{rule}' was renamed in Minecraft 26.1: use '{RENAMED_GAMERULES[name]}'"
    if ":" not in rule or rule.startswith("minecraft:"):
        return f"unknown game rule '{rule}' for Minecraft 26.x"
    return None  # namespaced rules from plugins or data packs are passed through


def generator_plugin(project: Project, generator: str, where, problems: Problems):
    """Map a generator id such as 'VoidGen' or 'Terra:OVERWORLD' to its catalog id."""
    plugin_name = generator.split(":", 1)[0]
    for pid, entry in project.catalog.items():
        provides = [g.lower() for g in entry.get("generators", [])]
        if plugin_name.lower() in provides or pid == plugin_name.lower():
            return pid
    problems.add(where, f"no catalog entry provides generator '{plugin_name}' "
                        f"(add it to that plugin's 'generators' list in plugins/catalog.yaml)")
    return None


def _resolve_plugins(project: Project, problems: Problems):
    catalog = project.catalog
    wanted: dict[str, set] = {}

    def want(pid, label):
        wanted.setdefault(pid, set()).add(label)

    server = project.server
    want(IMPLIED["always"], "implied")
    for pid in server.data.get("plugins", []):
        want(pid, f"server/{server.name}")
    for g in project.groups:
        for pid in g.data.get("plugins", []):
            want(pid, f"group/{g.name}")
        if g.data.get("portals"):
            want(IMPLIED["portals"], f"group/{g.name}")
        if g.data.get("inventories"):
            want(IMPLIED["inventories"], f"group/{g.name}")
    bake = set()
    for w in project.worlds:
        for pid in w.data.get("plugins", []):
            want(pid, f"world/{w.name}")
        if w.generator:
            pid = generator_plugin(project, w.generator, w.file, problems)
            if pid:
                want(pid, f"world/{w.name}")
                if w.builds:
                    bake.add(pid)
        if w.builds:
            bake.add(BUILD_TOOL)

    def close(ids, label_for):
        todo = list(ids)
        while todo:
            pid = todo.pop()
            entry = catalog.get(pid)
            if entry is None:
                continue
            for req in entry.get("requires", []):
                if label_for(req, pid):
                    todo.append(req)

    def add_req(req, pid):
        new = req not in wanted
        want(req, f"requires/{pid}")
        return new

    close(list(wanted), add_req)
    bake_closed = set(bake)

    def add_bake(req, pid):
        new = req not in bake_closed
        bake_closed.add(req)
        return new

    close(list(bake), add_bake)

    for pid, labels in wanted.items():
        if pid not in catalog:
            problems.add("plugins/catalog.yaml", f"unknown plugin '{pid}' (needed by {', '.join(sorted(labels))})")
    for pid in bake_closed:
        if pid not in catalog:
            problems.add("plugins/catalog.yaml", f"unknown plugin '{pid}' (needed to paste builds)")

    project.plugins = {pid: sorted(labels) for pid, labels in sorted(wanted.items())}
    project.bake_plugins = sorted(bake_closed)


def server_files(root: Path):
    return sorted((root / "servers").glob("*.yaml"))
