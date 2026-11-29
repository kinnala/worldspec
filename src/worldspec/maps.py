"""Preparing world folders from template and script sources."""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path

from .errors import BuildError
from .spec import hash_path, version_tuple

# Removed from every prepared world: per-copy identity (uid.dat, Paper's metadata.dat holds the world
# UUID), locks and the template author's own players.
STRIP = ("session.lock", "uid.dat", "data/paper/metadata.dat", "playerdata", "advancements", "stats", "players")


def level_version(world_dir: Path):
    """(name, data_version) from level.dat, or (None, None) if it cannot be read."""
    import nbtlib

    try:
        root = nbtlib.load(world_dir / "level.dat")
    except Exception:
        return None, None
    data = root.get("Data", root)
    version = data.get("Version") if hasattr(data, "get") else None
    if not version:
        return None, None
    return str(version.get("Name")), int(version.get("Id", 0))


def find_world_root(path: Path, layout: str):
    """Locate the world folder in a template. Returns (world folder, folder holding level.dat or None).

    legacy (before 26.1): the folder with level.dat and region/.
    dimensions (26.1+): a dimension folder (region/, data/), or a whole level export, whose
    Overworld is dimensions/minecraft/overworld.
    """
    levels = sorted((p.parent for p in path.rglob("level.dat")), key=lambda p: len(p.parts))
    regions = sorted((p.parent for p in path.rglob("region") if p.is_dir()), key=lambda p: len(p.parts))
    if layout == "legacy":
        if not levels:
            raise BuildError(f"no level.dat found in {path}")
        return levels[0], levels[0]
    for level in levels:
        ow = level / "dimensions" / "minecraft" / "overworld"
        if ow.is_dir():
            return ow, level
    if levels and (levels[0] / "region").is_dir():
        raise BuildError(f"{levels[0]} is a pre-26.1 world. Upgrade it by opening it once as the main world "
                         f"of a 26.x server or client, then use the upgraded folder as the template")
    if not regions:
        raise BuildError(f"no world found in {path} (expected a region/ folder)")
    return regions[0], None


def strip(world_dir: Path):
    for name in STRIP:
        p = world_dir / name
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()


def check_version(world, level_dir, server_minecraft: str, log):
    if level_dir is None:
        log(f"note: world/{world.name}: no level.dat in the template, so its Minecraft version is not checked")
        return
    name, _ = level_version(level_dir)
    if name is None:
        raise BuildError(f"world/{world.name}: cannot read level.dat in {level_dir}")
    if version_tuple(name) > version_tuple(server_minecraft):
        raise BuildError(f"world/{world.name}: map was saved with Minecraft {name}, "
                         f"newer than the server's {server_minecraft}")
    declared = world.map.get("minecraft")
    if declared and declared != name:
        log(f"warning: world/{world.name}: map.minecraft says {declared}, level.dat says {name}")


def _extract(archive: Path, dest: Path):
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            z.extractall(dest)
    elif tarfile.is_tarfile(archive):
        with tarfile.open(archive) as t:
            t.extractall(dest, filter="data")
    else:
        raise BuildError(f"{archive}: not a zip or tar archive")


def prepare(world, project, dest: Path, cache, http, log=print) -> bool:
    """Write the world's starting folder to `dest`. Returns False for sources Minecraft generates itself."""
    m = world.map
    if m["source"] in ("vanilla", "generator"):
        return False
    with tempfile.TemporaryDirectory(dir=cache.dir) as tmp:
        tmp = Path(tmp)
        if m["source"] == "template":
            src = _template(world, cache, http, tmp)
        else:
            src = _script(world, cache, log)
        root, level = find_world_root(src, project.server.layout)
        check_version(world, level, project.server.minecraft, log)
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(root, dest, symlinks=False)
    strip(dest)
    return True


def _template(world, cache, http, tmp: Path) -> Path:
    m = world.map
    if "path" in m:
        path = world.dir / m["path"]
        if path.is_dir():
            return path
        _extract(path, tmp / "x")
        return tmp / "x"
    archive = cache.fetch({"url": m["url"], "hashes": {"sha256": m["sha256"]}, "filename": "map"}, http, world.dir)
    _extract(archive, tmp / "x")
    return tmp / "x"


def _script(world, cache, log) -> Path:
    """Run the map script once per distinct input; outputs are cached by a hash of the inputs."""
    m = world.map
    h = hashlib.sha256()
    h.update(m["run"].encode())
    h.update(m["minecraft"].encode())
    for p in sorted(m.get("inputs", [])):
        h.update(p.encode())
        h.update(hash_path(world.dir / p).encode())
    key = h.hexdigest()[:24]
    out = cache.dir / "scripts" / key
    if (out / ".done").exists():
        log(f"world/{world.name}: script output cached ({key[:8]})")
        return out / "world"
    if out.exists():
        shutil.rmtree(out)
    (out / "world").mkdir(parents=True)
    log(f"world/{world.name}: running {m['run']}")
    env = dict(os.environ, OUT=str(out / "world"), WORLDSPEC_MINECRAFT=m["minecraft"], WORLDSPEC_WORLD=world.name)
    proc = subprocess.run(m["run"], shell=True, cwd=world.dir, env=env, capture_output=True, text=True)
    (out / "script.log").write_text(proc.stdout + proc.stderr, encoding="utf-8")
    if proc.returncode != 0:
        tail = "\n".join((proc.stdout + proc.stderr).strip().splitlines()[-15:])
        shutil.rmtree(out, ignore_errors=True)
        raise BuildError(f"world/{world.name}: map script failed (exit {proc.returncode}):\n{tail}")
    (out / ".done").write_text(key)
    return out / "world"
