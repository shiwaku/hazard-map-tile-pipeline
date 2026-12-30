"""Pages の公開対象とハッシュを、ダウンロードや実データ生成なしで検査する。"""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import pages_tiles as tiles


class PagesTiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.site = self.root / "site"
        self.site.mkdir()
        (self.site / "index.html").write_text("viewer")
        self.bundle = self.root / "release"
        self.ids = ["river-b", "river-a"]
        for name in [*self.ids, "local-only"]:
            (self.root / f"{name}.pmtiles").write_bytes(name.encode())
        with patch.object(tiles, "metadata", return_value={"format": "webp"}):
            self.config = tiles.prepare(self.root, self.bundle, "tiles-2026-12-30.1", self.ids)

    def download(self, args, check):
        self.assertTrue(check)
        self.assertEqual(args[:5], ["gh", "release", "download", self.config["tag"], "--dir"])
        self.assertEqual(args[6::2], ["--pattern"] * 3)
        self.assertEqual(args[7::2], ["datasets.json", "river-b.pmtiles", "river-a.pmtiles"])
        shutil.copytree(self.bundle, args[5], dirs_exist_ok=True)

    def test_checked_in_release(self):
        config = tiles.read_json(tiles.CONFIG)
        self.assertEqual(len(tiles.assets(config)), len(config["layers"]) + 1)
        for name in config["layers"]:
            self.assertTrue((ROOT / "config" / f"{name}.conf.example").is_file(), name)

    def test_release_only_contains_selected_layers(self):
        files = sorted(p.name for p in self.bundle.iterdir())
        self.assertEqual(files, ["datasets.json", "river-a.pmtiles", "river-b.pmtiles"])
        (self.bundle / "other.pmtiles").write_bytes(b"extra")
        with patch.object(subprocess, "run", self.download):
            tiles.install(self.config, self.site)
        self.assertEqual(sorted(p.name for p in self.site.iterdir()), sorted(files + ["index.html"]))
        rows = tiles.read_json(self.site / tiles.INDEX)["datasets"]
        self.assertEqual([row["id"] for row in rows], self.ids)

    def test_bad_download_does_not_publish_partial_data(self):
        for file in tiles.assets(self.config):
            path = self.bundle / file
            original = path.read_bytes()
            for damaged in (None, b"wrong version"):
                with self.subTest(file=file, missing=damaged is None):
                    if damaged is None:
                        path.unlink()
                    else:
                        path.write_bytes(damaged)
                    with patch.object(subprocess, "run", self.download), self.assertRaises(ValueError):
                        tiles.install(self.config, self.site)
                    self.assertEqual(list(self.site.iterdir()), [self.site / "index.html"])
                    path.write_bytes(original)

    def test_reject_inconsistent_index_even_if_hash_matches(self):
        path = self.bundle / tiles.INDEX
        original = path.read_text(encoding="utf-8")
        for change in ({"pmtiles": "../river-b.pmtiles"}, {"id": "river-a"},
                       {"tilejson": "tiles.json"}, {"metadata": {"format": "png"}}):
            with self.subTest(change=change):
                index = json.loads(original)
                index["datasets"][0].update(change)
                tiles.write_json(path, index)
                self.config["datasets_sha256"] = tiles.digest(path)
                with self.assertRaisesRegex(ValueError, "datasets.json"):
                    tiles.verify(self.config, self.bundle)

    def test_reject_stale_files(self):
        (self.site / "old.pmtiles").write_bytes(b"old")
        with patch.object(subprocess, "run") as download, self.assertRaises(ValueError):
            tiles.install(self.config, self.site)
        download.assert_not_called()

    def test_reject_unpinned_or_unsafe_input(self):
        with self.assertRaises(ValueError):
            tiles.assets({**self.config, "tag": "latest"})
        with self.assertRaises(ValueError):
            tiles.assets({**self.config, "datasets_sha256": "invalid"})
        for names in ([], ["river", "river"], ["../work"], ["*"], ["--help"], ["a/b"]):
            with self.subTest(names=names), self.assertRaises(ValueError):
                tiles.check_ids(self.config["tag"], names)


if __name__ == "__main__":
    unittest.main()
