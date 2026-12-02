import pytest

from conftest import edit_yaml
from worldspec.errors import SpecError
from worldspec.spec import load_project


def load(root):
    return load_project(root / "servers" / "main.yaml")


def test_example_resolves(example):
    p = load(example)
    assert [g.name for g in p.groups] == ["hub", "pvp", "smp", "creative"]  # required group first
    assert [w.name for w in p.worlds] == ["hub", "pvp_lobby", "pvp_arena", "ffa_arena", "smp", "smp_nether", "smp_end", "creative"]
    assert set(p.plugins) == {"duels", "fancynpcs", "griefprevention", "luckperms", "essentialsx", "multiverse-core", "multiverse-inventories",
                              "multiverse-netherportals", "viabackwards", "viaversion", "voidgen", "worldedit", "worldguard"}
    assert p.plugins["worldedit"] == ["requires/worldguard"]
    assert p.plugins["voidgen"] == ["world/hub", "world/pvp_lobby"]
    assert p.bake_plugins == ["voidgen", "worldedit"]


def test_requires_cycle(example):
    edit_yaml(example / "groups" / "hub.yaml", lambda d: d.update(requires=["pvp"]))
    with pytest.raises(SpecError, match="requires cycle"):
        load(example)


def test_world_in_two_groups(example):
    edit_yaml(example / "groups" / "pvp.yaml", lambda d: d["worlds"].append("smp"))
    with pytest.raises(SpecError, match="already in group"):
        load(example)


def test_unknown_plugin_and_generator(example):
    edit_yaml(example / "worlds" / "ffa_arena" / "world.yaml", lambda d: d.update(plugins=["nope"]))
    edit_yaml(example / "worlds" / "smp" / "world.yaml", lambda d: d.update(generator="Terra:OVERWORLD"))
    with pytest.raises(SpecError) as e:
        load(example)
    text = str(e.value)
    assert "unknown plugin 'nope'" in text and "generator 'Terra'" in text


def test_reference_checks(example):
    edit_yaml(example / "servers" / "main.yaml", lambda d: d.update(defaultWorld="smp_nether"))
    edit_yaml(example / "groups" / "smp.yaml",
              lambda d: d["portals"].update(nether={"from": "smp", "to": "smp_end"}))
    edit_yaml(example / "worlds" / "hub" / "world.yaml",
              lambda d: d["builds"][0].update(schematic="missing.schem"))
    with pytest.raises(SpecError) as e:
        load(example)
    msgs = "\n".join(e.value.messages)
    assert "must have environment 'normal'" in msgs
    assert "expected 'nether'" in msgs
    assert "schematic not found" in msgs


def test_schema_errors_are_reported_with_location(example):
    edit_yaml(example / "worlds" / "smp" / "world.yaml", lambda d: d.update(lifecycle="forever"))
    with pytest.raises(SpecError, match=r"\[lifecycle\]"):
        load(example)


def test_keep_paths_must_be_directories(example):
    edit_yaml(example / "plugins" / "catalog.yaml", lambda d: d["essentialsx"].update(keep=["userdata.yml"]))
    with pytest.raises(SpecError, match="essentialsx/keep/0"):
        load(example)


def test_griefprevention_lists_every_world(example):
    # GriefPrevention guesses a mode for unlisted worlds (Survival, i.e. claims on, for any
    # normal world), so claims stay limited to the creative world only if every world is listed
    import yaml
    modes = yaml.safe_load((example / "groups/config/griefprevention.yml").read_text())
    modes = modes["GriefPrevention"]["Claims"]["Mode"]
    assert set(modes) == {w.name for w in load(example).worlds}
    assert {w for w, m in modes.items() if m != "Disabled"} == {"creative"}


# --- the duel arena: protected blocks and cleanup stay consistent with the arena and kits

def _schematic(path):
    """(size, offset, set of block types) of a Sponge v3 schematic."""
    import nbtlib
    s = nbtlib.load(path)
    s = s.get("Schematic", s)
    size = (int(s["Width"]), int(s["Height"]), int(s["Length"]))
    types = {k.split("[")[0].removeprefix("minecraft:") for k in s["Blocks"]["Palette"]} - {"air"}
    return size, tuple(int(v) for v in s.get("Offset", [0, 0, 0])), types


def _arena_box(example):
    """Where pvp_arena's schematic lands: min corner = `at` + Offset, as WorldEdit pastes it."""
    world = yaml.safe_load((example / "worlds/pvp_arena/world.yaml").read_text())
    build = world["builds"][0]
    size, offset, types = _schematic(example / "worlds/pvp_arena" / build["schematic"])
    lo = tuple(build["at"][k] + o for k, o in zip("xyz", offset))
    return lo, tuple(a + n - 1 for a, n in zip(lo, size)), types


import re
import yaml

FILL = re.compile(r"execute in minecraft:pvp_arena run minecraft:fill (-?\d+) (-?\d+) (-?\d+) (-?\d+) (-?\d+) (-?\d+) "
                  r"minecraft:air replace minecraft:(\w+)")
# kit items that place a block, and the block to clear
PLACES = {"cobweb": "cobweb", "water_bucket": "water", "lava_bucket": "lava", "powder_snow_bucket": "powder_snow"}


def test_arena_blacklist_protects_every_arena_block(example):
    _, _, types = _arena_box(example)
    text = (example / "worlds/pvp_arena/config/blacklist.txt").read_text()
    listed = set(re.search(r"^\[(.*)\]$", text, re.M).group(1).split(","))
    assert types <= listed, f"add to blacklist.txt: {sorted(types - listed)}"
    assert not listed & set(PLACES.values()), "players' blocks must stay breakable"


def test_arena_cleanup_covers_every_arena_and_the_kits_blocks(example):
    import json
    duels = example / "groups/config/duels"
    arenas = json.loads((duels / "arenas.json").read_text())
    kits = json.loads((duels / "kits.json").read_text())
    aliases = yaml.safe_load((example / "servers/config/commands.yml").read_text())["aliases"]
    end = yaml.safe_load((example / "groups/config/duels.yml").read_text())["duel"]["match"]["end-commands"]
    assert end["enabled"] and any(c.startswith("duels-clean-%arena%") for c in end["commands"])

    placed = {PLACES[i["item"]["id"].removeprefix("minecraft:")]
              for kit in kits.values() for slot in kit["items"].values() for i in slot.values()
              if i["item"]["id"].removeprefix("minecraft:") in PLACES}
    assert placed  # the diamondpot kit has cobwebs and a water bucket
    lo, hi, _ = _arena_box(example)
    for arena in arenas:
        cmds = aliases[f"duels-clean-{arena['name']}"]
        for p in arena["positions"].values():
            assert p["world"] == "pvp_arena" and all(lo[i] <= v <= hi[i] for i, v in enumerate((p["x"], p["y"], p["z"])))
        for block in placed:
            fills = [tuple(map(int, m.groups()[:6])) for c in cmds if (m := FILL.search(c)) and m.group(7) == block]
            for f in fills:  # one fill may change at most 32768 blocks
                assert (f[3] - f[0] + 1) * (f[4] - f[1] + 1) * (f[5] - f[2] + 1) <= 32768
            for x in range(lo[0], hi[0] + 1):  # the slices cover the box along x, full height and depth
                assert any(f[0] <= x <= f[3] and f[1] <= lo[1] and f[4] >= hi[1] and f[2] <= lo[2] and f[5] >= hi[2]
                           for f in fills), f"{block} not cleared at x={x} in {arena['name']}"
        assert any("run minecraft:kill @e[type=!minecraft:player" in c for c in cmds)
