#!/usr/bin/env python3
"""Stands in for `java -jar server.jar` during bake tests: does what WorldspecBaker would."""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(__file__))
from conftest import make_dim  # noqa: E402

job = json.loads(Path("plugins/WorldspecBaker/bake.json").read_text())
assert Path("eula.txt").read_text().strip() == "eula=true"
assert Path("plugins/worldspec-baker.jar").exists()
errors, pasted = [], 0
for w in job["worlds"]:
    if os.environ.get("FAKE_LEGACY"):
        wd = Path("worlds") / w["name"]  # before 26.1: one folder per world
    else:
        wd = Path("worlds/_worldspec_bake/dimensions/minecraft") / w["name"]  # 26.x layout
    if not (wd / "region").exists():
        make_dim(wd)
    (wd / "uid.dat").write_text("x")  # must be stripped by worldspec
    for b in w["builds"]:
        if not Path(b["schematic"]).exists():
            errors.append(f"missing {b['schematic']}")
            continue
        (wd / "pasted.txt").open("a").write(f"{Path(b['schematic']).name}@{b['x']},{b['y']},{b['z']}\n")
        pasted += 1
Path(os.environ.get("FAKE_BAKE_COUNT", "/dev/null")).open("a").write("1")
Path("plugins/WorldspecBaker/result.json").write_text(json.dumps({"ok": not errors, "errors": errors,
                                                                    "pasted": pasted}))
