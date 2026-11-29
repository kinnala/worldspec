import hashlib

import pytest

from worldspec.errors import BuildError
from worldspec.sources import Cache, resolve_plugin


class Http:
    github_headers = {}

    def __init__(self, routes, blobs=None):
        self.routes, self.blobs = routes, blobs or {}

    def get_json(self, url, headers=None):
        return self.routes.get(url)

    def download(self, url, dest):
        dest.write_bytes(self.blobs[url])


def test_hangar(tmp_path):
    http = Http({"https://hangar.papermc.io/api/v1/projects/Multiverse-Core/versions/5.8.2": {
        "downloads": {"PAPER": {"downloadUrl": "https://cdn/mv.jar",
                                "fileInfo": {"name": "multiverse-core-5.8.2.jar", "sha256Hash": "ab" * 32}}}}})
    r = resolve_plugin("multiverse-core", {"source": "hangar", "project": "Multiverse/Multiverse-Core",
                                           "version": "5.8.2"}, http, tmp_path, Cache(tmp_path / "c"))
    assert r["url"] == "https://cdn/mv.jar" and r["hashes"] == {"sha256": "ab" * 32}
    assert r["filename"] == "multiverse-core-5.8.2.jar"


def test_hangar_external_download_is_pinned_by_hashing(tmp_path):
    http = Http({"https://hangar.papermc.io/api/v1/projects/X/versions/1": {
        "downloads": {"PAPER": {"externalUrl": "https://ext/x.jar", "fileInfo": None}}}},
        {"https://ext/x.jar": b"jar"})
    r = resolve_plugin("x", {"source": "hangar", "project": "X", "version": "1"}, http, tmp_path,
                       Cache(tmp_path / "c"))
    assert r["hashes"]["sha256"] == hashlib.sha256(b"jar").hexdigest()


def test_url_and_file(tmp_path):
    (tmp_path / "vendor").mkdir()
    (tmp_path / "vendor/a.jar").write_bytes(b"a")
    cache = Cache(tmp_path / "c")
    r = resolve_plugin("a", {"source": "file", "path": "vendor/a.jar"}, None, tmp_path, cache)
    assert r["hashes"]["sha256"] == hashlib.sha256(b"a").hexdigest()
    assert cache.fetch(r, None, tmp_path) == tmp_path / "vendor/a.jar"
    (tmp_path / "vendor/a.jar").write_bytes(b"changed")
    with pytest.raises(BuildError, match="checksum mismatch"):
        cache.fetch(r, None, tmp_path)

    http = Http({}, {"https://x/b.jar": b"b"})
    r = resolve_plugin("b", {"source": "url", "url": "https://x/b.jar"}, http, tmp_path, cache)
    assert cache.fetch(r, None, tmp_path).read_bytes() == b"b"  # already cached while pinning


def test_github_missing_asset_lists_assets(tmp_path):
    http = Http({"https://api.github.com/repos/o/r/releases/tags/v1": {"assets": [{"name": "other.jar"}]}})
    with pytest.raises(BuildError, match="Assets: other.jar"):
        resolve_plugin("r", {"source": "github", "repo": "o/r", "tag": "v1", "asset": "r.jar"}, http,
                       tmp_path, Cache(tmp_path / "c"))


def test_github_uses_published_digest(tmp_path):
    http = Http({"https://api.github.com/repos/o/r/releases/tags/v1": {"assets": [
        {"name": "r.jar", "browser_download_url": "https://dl/r.jar", "digest": "sha256:" + "c" * 64}]}})
    r = resolve_plugin("r", {"source": "github", "repo": "o/r", "tag": "v1", "asset": "r.jar"}, http,
                       tmp_path, Cache(tmp_path / "c"))
    assert r == {"version": "v1", "url": "https://dl/r.jar", "filename": "r.jar",
                 "hashes": {"sha256": "c" * 64}, "source": "github", "pin": r["pin"]}
