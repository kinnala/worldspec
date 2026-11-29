"""`worldspec plan`: what a build would change compared with the last build output."""

from __future__ import annotations

import json
from pathlib import Path

from .lock import check_project, read_lock
from .spec import load_project


def diff(server_file, previous: Path, root=None) -> list:
    project = load_project(server_file, root)
    lock = read_lock(project.root)
    lines = [f"! {p}" for p in check_project(project, lock)]

    old = {}
    plan_file = Path(previous) / "plan.json"
    if plan_file.exists():
        old = json.loads(plan_file.read_text())
    else:
        lines.append(f"(no previous build at {previous}; everything is new)")

    if old and (old.get("paperBuild"), old.get("minecraft")) != (project.server.paper_build,
                                                                  project.server.minecraft):
        lines.append(f"~ paper {old.get('minecraft')}+{old.get('paperBuild')} -> "
                     f"{project.server.minecraft}+{project.server.paper_build}")

    old_plugins = {k: v.get("version") for k, v in old.get("plugins", {}).items()}
    new_plugins = {pid: (lock["plugins"].get(pid) or {}).get("version", "?") for pid in project.plugins}
    for pid in sorted(set(old_plugins) | set(new_plugins)):
        a, b = old_plugins.get(pid), new_plugins.get(pid)
        if a is None:
            lines.append(f"+ plugin {pid} {b}")
        elif b is None:
            lines.append(f"- plugin {pid} {a} (its kept data stays on the volume)")
        elif a != b:
            lines.append(f"~ plugin {pid} {a} -> {b} (back up before deploying: it may migrate its data)")

    old_worlds = {w["name"]: w for w in old.get("worlds", [])}
    for w in project.worlds:
        prev = old_worlds.pop(w.name, None)
        h = w.spec_hash(project.root)
        if prev is None:
            lines.append(f"+ world {w.name} ({w.lifecycle})")
        elif prev["lifecycle"] != w.lifecycle:
            lines.append(f"~ world {w.name}: lifecycle {prev['lifecycle']} -> {w.lifecycle}")
        elif prev["specHash"] != h:
            if w.lifecycle == "persistent":
                lines.append(f"! world {w.name}: map/builds changed, but it is persistent: "
                             f"existing servers keep their terrain")
            else:
                lines.append(f"~ world {w.name}: map/builds changed (rebuilt on next start)")
    for name, prev in old_worlds.items():
        note = " (its folder stays on the volume)" if prev["lifecycle"] == "persistent" else ""
        lines.append(f"- world {name}{note}")
    if len(lines) == 0:
        lines.append("no changes")
    return lines
