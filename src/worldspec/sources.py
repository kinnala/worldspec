"""Resolving plugin and Paper versions to download URLs + checksums, and cached downloads."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

from .errors import BuildError

USER_AGENT = "worldspec/0.1 (declarative Paper server builder)"
MODRINTH = "https://api.modrinth.com/v2"
HANGAR = "https://hangar.papermc.io/api/v1"
GITHUB = "https://api.github.com"
FILL = "https://fill.papermc.io/v3/projects/paper"

# Catalog fields that decide which artifact a plugin resolves to. If any changes, the lock is stale.
PIN_FIELDS = ("source", "project", "version", "repo", "tag", "asset", "url", "sha256", "path")


def fingerprint(entry: dict) -> str:
    pinned = {k: entry.get(k) for k in PIN_FIELDS if entry.get(k) is not None}
    return hashlib.sha256(json.dumps(pinned, sort_keys=True).encode()).hexdigest()[:16]


class Http:
    """Small wrapper so tests can substitute a fake."""

    def __init__(self):
        import requests

        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT
        token = os.environ.get("GITHUB_TOKEN")
        self.github_headers = {"Authorization": f"Bearer {token}"} if token else {}

    def get_json(self, url, headers=None):
        import requests

        try:
            r = self.session.get(url, headers=headers or {}, timeout=30)
        except requests.RequestException as exc:
            raise BuildError(f"GET {url} failed: {exc.__class__.__name__}: {exc}")
        if r.status_code == 404:
            return None
        if r.status_code >= 400:
            raise BuildError(f"GET {url} failed: HTTP {r.status_code} {r.text[:200]}")
        return r.json()

    def download(self, url, dest: Path):
        import requests

        try:
            with self.session.get(url, stream=True, timeout=120) as r:
                if r.status_code >= 400:
                    raise BuildError(f"download {url} failed: HTTP {r.status_code}")
                with open(dest, "wb") as fh:
                    for chunk in r.iter_content(1 << 20):
                        fh.write(chunk)
        except requests.RequestException as exc:
            raise BuildError(f"download {url} failed: {exc.__class__.__name__}: {exc}")


# ---------------------------------------------------------------- resolvers

def resolve_plugin(pid: str, entry: dict, http: Http, root: Path, cache: "Cache") -> dict:
    source = entry["source"]
    fn = {
        "modrinth": _modrinth,
        "hangar": _hangar,
        "github": _github,
        "url": _url,
        "file": _file,
    }[source]
    resolved = fn(pid, entry, http, root, cache)
    resolved["source"] = source
    resolved["pin"] = fingerprint(entry)
    return resolved


def _modrinth(pid, entry, http, root, cache):
    versions = http.get_json(f"{MODRINTH}/project/{entry['project']}/version")
    if versions is None:
        raise BuildError(f"{pid}: Modrinth project '{entry['project']}' not found")
    matches = [v for v in versions if v.get("version_number") == entry["version"]]
    server_loaders = {"paper", "bukkit", "spigot", "folia", "purpur"}
    matches.sort(key=lambda v: not (server_loaders & set(v.get("loaders", []))))
    if not matches:
        recent = ", ".join(dict.fromkeys(v.get("version_number", "?") for v in versions[:12]))
        raise BuildError(f"{pid}: Modrinth has no version '{entry['version']}'. Recent versions: {recent}")
    files = matches[0].get("files", [])
    primary = next((f for f in files if f.get("primary")), files[0] if files else None)
    if primary is None:
        raise BuildError(f"{pid}: Modrinth version '{entry['version']}' has no files")
    return {
        "version": entry["version"],
        "url": primary["url"],
        "filename": primary["filename"],
        "hashes": {"sha512": primary["hashes"]["sha512"]},
    }


def _hangar(pid, entry, http, root, cache):
    slug = entry["project"].split("/")[-1]
    data = http.get_json(f"{HANGAR}/projects/{slug}/versions/{entry['version']}")
    if data is None:
        raise BuildError(f"{pid}: Hangar has no version '{entry['version']}' of '{slug}'")
    dl = (data.get("downloads") or {}).get("PAPER")
    if not dl:
        raise BuildError(f"{pid}: Hangar version '{entry['version']}' has no Paper download")
    url = dl.get("downloadUrl") or dl.get("externalUrl")
    info = dl.get("fileInfo") or {}
    out = {"version": entry["version"], "url": url, "filename": info.get("name") or f"{pid}.jar"}
    if info.get("sha256Hash"):
        out["hashes"] = {"sha256": info["sha256Hash"]}
    else:  # external download: pin what we get today
        out["hashes"] = {"sha256": cache.hash_remote(url, http)}
    return out


def _github(pid, entry, http, root, cache):
    rel = http.get_json(f"{GITHUB}/repos/{entry['repo']}/releases/tags/{entry['tag']}", http.github_headers)
    if rel is None:
        raise BuildError(f"{pid}: GitHub release '{entry['tag']}' not found in {entry['repo']}")
    asset = next((a for a in rel.get("assets", []) if a.get("name") == entry["asset"]), None)
    if asset is None:
        names = ", ".join(a.get("name", "?") for a in rel.get("assets", []))
        raise BuildError(f"{pid}: release {entry['tag']} has no asset '{entry['asset']}'. Assets: {names}")
    url = asset["browser_download_url"]
    digest = asset.get("digest") or ""
    sha = digest.split(":", 1)[1] if digest.startswith("sha256:") else cache.hash_remote(url, http)
    return {"version": entry["tag"], "url": url, "filename": entry["asset"], "hashes": {"sha256": sha}}


def _url(pid, entry, http, root, cache):
    url = entry["url"]
    sha = entry.get("sha256") or cache.hash_remote(url, http)
    return {"version": entry.get("version", "url"), "url": url,
            "filename": url.rstrip("/").split("/")[-1] or f"{pid}.jar", "hashes": {"sha256": sha}}


def _file(pid, entry, http, root, cache):
    path = root / entry["path"]
    if not path.exists():
        raise BuildError(f"{pid}: file not found: {path}")
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    if entry.get("sha256") and entry["sha256"] != sha:
        raise BuildError(f"{pid}: {path} does not match the sha256 in the catalog")
    return {"version": entry.get("version", "file"), "path": entry["path"], "filename": path.name,
            "hashes": {"sha256": sha}}


def resolve_paper(minecraft: str, build: int, http: Http) -> dict:
    builds = http.get_json(f"{FILL}/versions/{minecraft}/builds")
    if not builds:
        raise BuildError(f"Paper has no builds for Minecraft {minecraft}")
    if isinstance(builds, dict):  # error object from the API
        raise BuildError(f"Paper API: {builds.get('message', builds)}")
    match = next((b for b in builds if b.get("id") == build), None)
    if match is None:
        stable = [b["id"] for b in builds if b.get("channel") == "STABLE"][:5]
        raise BuildError(f"Paper {minecraft} has no build {build}. Recent stable builds: {stable}")
    dl = match["downloads"]["server:default"]
    sha = (dl.get("checksums") or {}).get("sha256")
    if not sha:
        raise BuildError(f"Paper {minecraft} build {build}: API returned no sha256")
    return {"url": dl["url"], "filename": dl.get("name", "server.jar"), "hashes": {"sha256": sha},
            "channel": match.get("channel")}


# ---------------------------------------------------------------- cache

class Cache:
    """Content-addressed download cache: blobs/<algo>-<hex>."""

    def __init__(self, root: Path):
        self.dir = Path(root)
        (self.dir / "blobs").mkdir(parents=True, exist_ok=True)

    def blob(self, hashes: dict) -> Path:
        algo, value = _strongest(hashes)
        return self.dir / "blobs" / f"{algo}-{value}"

    def fetch(self, entry: dict, http: Http | None, root: Path) -> Path:
        """Return a local path to the artifact described by a lock entry, verified."""
        if "path" in entry:
            path = root / entry["path"]
            _verify(path, entry["hashes"], what=str(path))
            return path
        target = self.blob(entry["hashes"])
        if target.exists():
            return target
        if http is None:
            raise BuildError(f"{entry.get('filename')}: not in cache and downloads are disabled (--offline)")
        with tempfile.NamedTemporaryFile(dir=self.dir, delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            http.download(entry["url"], tmp_path)
            _verify(tmp_path, entry["hashes"], what=entry["url"])
            shutil.move(tmp_path, target)
        finally:
            tmp_path.unlink(missing_ok=True)
        return target

    def hash_remote(self, url: str, http: Http) -> str:
        """Download once to pin a checksum (for sources that publish none)."""
        with tempfile.NamedTemporaryFile(dir=self.dir, delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            http.download(url, tmp_path)
            sha = hashlib.sha256(tmp_path.read_bytes()).hexdigest()
            shutil.move(tmp_path, self.dir / "blobs" / f"sha256-{sha}")
            return sha
        finally:
            tmp_path.unlink(missing_ok=True)


def _strongest(hashes: dict):
    for algo in ("sha512", "sha256", "sha1"):
        if hashes.get(algo):
            return algo, hashes[algo].lower()
    raise BuildError(f"no usable checksum in {hashes}")


def _verify(path: Path, hashes: dict, what: str):
    algo, expected = _strongest(hashes)
    h = hashlib.new(algo)
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    if h.hexdigest() != expected:
        raise BuildError(f"checksum mismatch for {what}: expected {algo} {expected[:16]}…, got {h.hexdigest()[:16]}…")
