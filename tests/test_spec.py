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
