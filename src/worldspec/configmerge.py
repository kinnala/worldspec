"""Merging config fragments from server, groups and worlds into one file per target path.

Conflicts (two fragments setting the same key to different values) are errors that
name both spec files, so they are easy to fix.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import yaml

from .errors import SpecError

MISSING = object()


@dataclass
class Fragment:
    to: str
    merge: str  # replace | yaml | json
    origin: str
    source: Path | None = None
    data: object = MISSING  # for generated fragments (already parsed)
    recopy: bool = False  # copied again after the server has started, before the startup commands

    def load(self):
        if self.data is not MISSING:
            return self.data
        text = self.source.read_text(encoding="utf-8")
        if self.merge == "yaml":
            return yaml.safe_load(text) or {}
        if self.merge == "json":
            return json.loads(text)
        return None

    def raw(self) -> bytes:
        return self.source.read_bytes()


def fragments_from(entries, base: Path, origin: str):
    out = []
    for f in entries:
        merge = f.get("merge") or _default_merge(f["to"])
        out.append(Fragment(f["to"], merge, origin, base / f["from"], recopy=bool(f.get("recopy"))))
    return out


def recopy_targets(fragments) -> list:
    """Targets that any fragment asks to be copied again before the startup commands."""
    return sorted({f.to for f in fragments if f.recopy})


def _default_merge(to: str):
    if to.endswith((".yml", ".yaml")):
        return "yaml"
    if to.endswith(".json"):
        return "json"
    return "replace"


def collect(project) -> list:
    frags = []
    s = project.server
    frags += fragments_from(s.data.get("files", []), s.file.parent, f"server/{s.name}")
    for g in project.groups:
        frags += fragments_from(g.data.get("files", []), g.file.parent, f"group/{g.name}")
    for w in project.worlds:
        frags += fragments_from(w.data.get("files", []), w.dir, f"world/{w.name}")
    return frags


def merge_all(fragments, defaults=None) -> dict:
    """Returns {target path: bytes}. `defaults` = {target: parsed data} applied underneath, never conflicting."""
    by_target: dict[str, list] = {}
    for frag in fragments:
        by_target.setdefault(frag.to, []).append(frag)
    defaults = defaults or {}
    problems = []
    out = {}
    for target in sorted(set(by_target) | set(defaults)):
        frags = by_target.get(target, [])
        modes = {f.merge for f in frags}
        if len(modes) > 1:
            problems.append(f"{target}: fragments use different merge modes ({', '.join(sorted(modes))}) "
                            f"in {', '.join(f.origin for f in frags)}")
            continue
        mode = modes.pop() if modes else ("json" if target.endswith(".json") else "yaml")
        if mode == "replace":
            contents = {f.raw() for f in frags}
            if len(contents) > 1:
                problems.append(f"{target}: replaced by different files in {', '.join(f.origin for f in frags)}")
                continue
            out[target] = contents.pop()
            continue
        merged, provenance = {}, {}
        for frag in frags:
            data = frag.load()
            if not isinstance(data, dict):
                problems.append(f"{target}: fragment from {frag.origin} must be a mapping at the top level "
                                f"to be merged; add `merge: replace` to copy it as it is")
                continue
            _merge(merged, data, provenance, frag.origin, target, (), problems)
        if target in defaults:
            merged = _under(defaults[target], merged)
        if mode == "yaml":
            out[target] = yaml.safe_dump(merged, sort_keys=False, allow_unicode=True).encode()
        else:
            out[target] = (json.dumps(merged, indent=2, ensure_ascii=False) + "\n").encode()
    if problems:
        raise SpecError(problems)
    return out


def _merge(dst: dict, src: dict, prov: dict, origin: str, target: str, path: tuple, problems: list):
    for key, value in src.items():
        here = path + (str(key),)
        if key not in dst:
            dst[key] = _copy(value)
            _mark(prov, here, value, origin)
            continue
        if isinstance(dst[key], dict) and isinstance(value, dict):
            _merge(dst[key], value, prov, origin, target, here, problems)
        elif dst[key] != value:
            problems.append(f"{target}: '{'.'.join(here)}' is set to {dst[key]!r} by {prov.get(here, '?')} "
                            f"and to {value!r} by {origin}")


def _mark(prov, path, value, origin):
    prov[path] = origin
    if isinstance(value, dict):
        for k, v in value.items():
            _mark(prov, path + (str(k),), v, origin)


def _copy(value):
    return json.loads(json.dumps(value))


def _under(base, top):
    """Deep-merge `top` over `base` (top wins)."""
    if not (isinstance(base, dict) and isinstance(top, dict)):
        return top
    out = _copy(base)
    for k, v in top.items():
        out[k] = _under(out[k], v) if k in out else v
    return out
