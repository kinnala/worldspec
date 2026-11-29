import hashlib
import io
import shutil
import zipfile
from pathlib import Path

import pytest
import yaml

EXAMPLE = Path(__file__).resolve().parent.parent / "example"
TESTS = Path(__file__).resolve().parent

PLUGIN_NAMES = {
    "multiverse-core": "Multiverse-Core",
    "multiverse-inventories": "Multiverse-Inventories",
    "multiverse-netherportals": "Multiverse-NetherPortals",
    "essentialsx": "Essentials",
    "griefprevention": "GriefPrevention",
    "viaversion": "ViaVersion",
    "viabackwards": "ViaBackwards",
    "packetevents": "packetevents",
    "zonepractice": "ZonePracticePro",
    "fancynpcs": "FancyNpcs",
    "luckperms": "LuckPerms",
    "worldguard": "WorldGuard",
    "worldedit": "WorldEdit",
    "voidgen": "VoidGen",
}


def fake_jar(name: str) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        info = zipfile.ZipInfo("plugin.yml", date_time=(2020, 1, 1, 0, 0, 0))
        z.writestr(info, f"name: {name}\nversion: test\nmain: x.Y\n")
    return buf.getvalue()


class FakeHttp:
    """Answers the Modrinth / GitHub / Fill API calls the example catalog makes."""

    github_headers = {}

    def __init__(self, catalog_path):
        self.catalog_path = catalog_path
        self.blobs = {}
        self.calls = []

    def _blob(self, url, content):
        self.blobs[url] = content
        return url

    def get_json(self, url, headers=None):
        self.calls.append(url)
        self.catalog = yaml.safe_load(Path(self.catalog_path).read_text())
        if url.startswith("https://api.modrinth.com/v2/project/"):
            project = url.split("/project/")[1].split("/")[0]
            pid = next(k for k, v in self.catalog.items() if v.get("project") == project)
            jar = fake_jar(PLUGIN_NAMES.get(pid, pid))
            u = self._blob(f"https://cdn.test/{project}.jar", jar)
            return [
                {"version_number": self.catalog[pid]["version"], "loaders": ["fabric"],
                 "files": [{"url": "https://cdn.test/wrong.jar", "filename": "wrong.jar", "primary": True,
                            "hashes": {"sha512": "0" * 128}}]},
                {"version_number": self.catalog[pid]["version"], "loaders": ["paper"],
                 "files": [{"url": u, "filename": f"{project}.jar", "primary": True,
                            "hashes": {"sha512": hashlib.sha512(jar).hexdigest()}}]},
            ]
        if url.startswith("https://api.github.com/repos/"):
            jar = fake_jar("Essentials")
            u = self._blob("https://github.test/EssentialsX-2.21.2.jar", jar)
            return {"assets": [{"name": "EssentialsX-2.21.2.jar", "browser_download_url": u,
                                "digest": "sha256:" + hashlib.sha256(jar).hexdigest()}]}
        if url.startswith("https://fill.papermc.io/"):
            jar = b"fake paper server"
            u = self._blob("https://fill.test/paper.jar", jar)
            return [{"id": 265, "channel": "STABLE", "downloads": {"server:default": {
                "name": "paper.jar", "url": u, "checksums": {"sha256": hashlib.sha256(jar).hexdigest()}}}}]
        raise AssertionError(f"unexpected GET {url}")

    def download(self, url, dest):
        self.calls.append(url)
        if url not in self.blobs:  # a `source: url` catalog entry
            catalog = yaml.safe_load(Path(self.catalog_path).read_text())
            pid = next(k for k, v in catalog.items() if v.get("url") == url)
            self.blobs[url] = fake_jar(PLUGIN_NAMES.get(pid, pid))
        Path(dest).write_bytes(self.blobs[url])


@pytest.fixture
def example(tmp_path):
    root = tmp_path / "repo"
    shutil.copytree(EXAMPLE, root)
    # `source: url` entries pin a real jar's sha256; FakeHttp serves a fake jar, so pin that instead
    def pin_fake_jars(catalog):
        for pid, entry in catalog.items():
            if entry.get("source") == "url":
                entry["sha256"] = hashlib.sha256(fake_jar(PLUGIN_NAMES.get(pid, pid))).hexdigest()
    edit_yaml(root / "plugins" / "catalog.yaml", pin_fake_jars)
    return root


@pytest.fixture
def http(example):
    return FakeHttp(example / "plugins" / "catalog.yaml")


def edit_yaml(path: Path, fn):
    data = yaml.safe_load(path.read_text())
    fn(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False))


def make_dim(world_dir: Path):
    """A 26.x dimension folder, as Paper writes plugin-created worlds."""
    (world_dir / "region").mkdir(parents=True, exist_ok=True)
    (world_dir / "region" / "r.0.0.mca").write_bytes(b"region")
    (world_dir / "data" / "paper").mkdir(parents=True, exist_ok=True)
    (world_dir / "data" / "paper" / "metadata.dat").write_bytes(b"uuid")


def make_level(world_dir: Path, version="26.3"):
    import nbtlib
    from nbtlib.tag import Compound, Int, String

    world_dir.mkdir(parents=True, exist_ok=True)
    nbtlib.File({"Data": Compound({"Version": Compound({"Name": String(version), "Id": Int(9999)})})},
                gzipped=True).save(world_dir / "level.dat")
