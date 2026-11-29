"""JSON Schemas for the spec files (draft 2020-12).

`worldspec schema --out DIR` writes them as files so editors (e.g. the YAML
language server) can offer completion and validation.
"""

NAME = {"type": "string", "pattern": r"^[a-z0-9][a-z0-9_\-]*$"}
STRINGS = {"type": "array", "items": {"type": "string"}}
NAMES = {"type": "array", "items": NAME, "uniqueItems": True}
COMMANDS = {"type": "array", "items": {"type": "string", "minLength": 1}}

FILES = {
    "type": "array",
    "items": {
        "type": "object",
        "additionalProperties": False,
        "required": ["from", "to"],
        "properties": {
            "from": {"type": "string"},
            "to": {"type": "string", "pattern": r"^(?!/)(?!.*\.\.).+"},
            "merge": {"enum": ["replace", "yaml", "json"]},
            "recopy": {
                "description": "Copy the file into place again once the server has started, right before the "
                               "startup commands: for plugins that rewrite their config on enable",
                "type": "boolean",
            },
        },
    },
}

HEADER = {
    "apiVersion": {"const": "worldspec/v1"},
    "name": NAME,
}

SERVER = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "worldspec Server",
    "type": "object",
    "additionalProperties": False,
    "required": ["apiVersion", "kind", "name", "paper", "defaultWorld", "groups"],
    "properties": {
        **HEADER,
        "kind": {"const": "Server"},
        "paper": {
            "type": "object",
            "additionalProperties": False,
            "required": ["minecraft", "build"],
            "properties": {
                "minecraft": {"type": "string"},
                "build": {"type": "integer", "minimum": 1},
            },
        },
        "java": {"type": "integer", "minimum": 17},
        "jvm": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "memory": {"type": "string", "pattern": r"^\d+[MG]$"},
                "flags": STRINGS,
            },
        },
        "defaultWorld": NAME,
        "groups": NAMES,
        "plugins": NAMES,
        "serverProperties": {"type": "object"},
        "playerData": {
            "description": "Folders of the default world that hold player state and are always kept",
            **STRINGS,
        },
        "commands": COMMANDS,
        "files": FILES,
        "onError": {"enum": ["fail", "warn"]},
        "commandTemplates": {"type": "object", "additionalProperties": {"type": "string"}},
    },
}

GROUP = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "worldspec Group",
    "type": "object",
    "additionalProperties": False,
    "required": ["apiVersion", "kind", "name", "worlds"],
    "properties": {
        **HEADER,
        "kind": {"const": "Group"},
        "worlds": {**NAMES, "minItems": 1},
        "requires": NAMES,
        "plugins": NAMES,
        "inventories": {
            "type": "object",
            "additionalProperties": False,
            "required": ["share"],
            "properties": {"share": STRINGS},
        },
        "portals": {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                kind: {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["from", "to"],
                    "properties": {"from": NAME, "to": NAME},
                }
                for kind in ("nether", "end")
            },
        },
        "commands": COMMANDS,
        "files": FILES,
    },
}

POS = {
    "type": "object",
    "additionalProperties": False,
    "required": ["x", "y", "z"],
    "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}, "z": {"type": "integer"}},
}

SEED = {"type": ["integer", "string"]}

MAP = {
    "type": "object",
    "required": ["source"],
    "oneOf": [
        {
            "additionalProperties": False,
            "properties": {
                "source": {"const": "vanilla"},
                "type": {"enum": ["normal", "flat", "amplified", "large_biomes"]},
                "seed": SEED,
            },
        },
        {
            "additionalProperties": False,
            "required": ["id"],
            "properties": {"source": {"const": "generator"}, "id": {"type": "string"}, "seed": SEED},
        },
        {
            "additionalProperties": False,
            "required": ["minecraft"],
            "properties": {
                "source": {"const": "template"},
                "path": {"type": "string"},
                "url": {"type": "string"},
                "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
                "minecraft": {"type": "string"},
            },
            "oneOf": [{"required": ["path"]}, {"required": ["url", "sha256"]}],
        },
        {
            "additionalProperties": False,
            "required": ["run", "minecraft"],
            "properties": {
                "source": {"const": "script"},
                "run": {"type": "string"},
                "inputs": STRINGS,
                "minecraft": {"type": "string"},
            },
        },
    ],
}

WORLD = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "worldspec World",
    "type": "object",
    "additionalProperties": False,
    "required": ["apiVersion", "kind", "name", "map"],
    "properties": {
        **HEADER,
        "kind": {"const": "World"},
        "environment": {"enum": ["normal", "nether", "end"]},
        "lifecycle": {"enum": ["rebuilt", "persistent"]},
        "map": MAP,
        "generator": {"type": "string"},
        "builds": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["schematic", "at"],
                "properties": {
                    "schematic": {"type": "string"},
                    "at": POS,
                    "rotate": {"enum": [0, 90, 180, 270]},
                },
            },
        },
        "plugins": NAMES,
        "multiverse": {
            "type": "object",
            "properties": {
                "spawn": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["x", "y", "z"],
                    "properties": {k: {"type": "number"} for k in ("x", "y", "z", "yaw", "pitch")},
                }
            },
            "additionalProperties": {"type": ["string", "number", "boolean"]},
        },
        "gamerules": {"type": "object", "additionalProperties": {"type": ["string", "number", "boolean"]}},
        "files": FILES,
        "commands": COMMANDS,
    },
}

CATALOG_ENTRY = {
    "type": "object",
    "required": ["source"],
    "properties": {
        "source": {"enum": ["modrinth", "hangar", "github", "url", "file"]},
        "requires": NAMES,
        "keep": {
            "description": "Directories inside the plugin's data folder that hold player state",
            "type": "array",
            "items": {"type": "string", "pattern": r"^(?!/)(?!.*\.\.).+/$"},
        },
        "state": {"enum": ["database", "none"]},
        "generators": {"description": "Generator names this plugin provides, e.g. VoidGen", **STRINGS},
        "folder": {"description": "Data folder name, if it differs from the name in plugin.yml", "type": "string"},
        "project": {"type": "string"},
        "version": {"type": "string"},
        "repo": {"type": "string"},
        "tag": {"type": "string"},
        "asset": {"type": "string"},
        "url": {"type": "string"},
        "sha256": {"type": "string", "pattern": "^[0-9a-f]{64}$"},
        "path": {"type": "string"},
    },
    "allOf": [
        {"if": {"properties": {"source": {"const": "modrinth"}}}, "then": {"required": ["project", "version"]}},
        {"if": {"properties": {"source": {"const": "hangar"}}}, "then": {"required": ["project", "version"]}},
        {"if": {"properties": {"source": {"const": "github"}}}, "then": {"required": ["repo", "tag", "asset"]}},
        {"if": {"properties": {"source": {"const": "url"}}}, "then": {"required": ["url"]}},
        {"if": {"properties": {"source": {"const": "file"}}}, "then": {"required": ["path"]}},
    ],
}

CATALOG = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "title": "worldspec plugin catalog",
    "type": "object",
    "propertyNames": NAME,
    "additionalProperties": CATALOG_ENTRY,
}

ALL = {"server": SERVER, "group": GROUP, "world": WORLD, "catalog": CATALOG}
