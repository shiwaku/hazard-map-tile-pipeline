"""Pages の公開対象とハッシュを、ダウンロードや実データ生成なしで検査する。"""

import json
import os
import re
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
        self.spec = {"hazard": "洪水", "indicator": "浸水深", "unit": "m", "tile_type": "numeric",
                     "factor": .01, "offset": 0, "points": [[95, 42]]}
        specs = self.root / "specs.json"
        tiles.write_json(specs, dict.fromkeys(self.ids, self.spec))
        self.release_specs = tiles.SPECS
        self.enterContext(patch.object(tiles, "SPECS", specs))
        self.meta = {"format": "webp", "indicator": {"hazard": "洪水", "name": "浸水深", "unit": "m"},
                     "datapng": {"tile_type": "numeric", "numeric": {"unit": "m", "factor": .01, "offset": 0}}}
        with patch.object(tiles, "metadata", return_value=self.meta):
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
        with patch.object(tiles, "SPECS", self.release_specs):
            specs = tiles.specifications(config["layers"])
        for name in config["layers"]:
            self.assertIn(name, specs)
            self.assertTrue((ROOT / "config" / f"{name}.conf.example").is_file(), name)

    def test_public_demo_links(self):
        # GitHub は改名前のリポジトリURLを転送するが、Pages の旧パスは404になる。
        owner, _, repo = os.environ.get("GITHUB_REPOSITORY", "").partition("/")
        slug = repo if owner == "shiwaku" else "hazardmap-tile-pipeline"
        demo = f"https://shiwaku.github.io/{slug}/"
        config = tiles.read_json(tiles.CONFIG)
        layer_links = {demo + f"?layer={name}" for name in config["layers"]}
        allowed = layer_links | {demo, demo + tiles.INDEX}
        allowed.update(demo + f"{name}.pmtiles" for name in config["layers"])
        for name in ("README.md", "data/README.md", "docs/README.md", "docs/deployment.md", "docs/design.md"):
            with self.subTest(document=name):
                doc = (ROOT / name).read_text(encoding="utf-8")
                links = set(re.findall(r"https://shiwaku\.github\.io/hazard[^)\s]+", doc))
                self.assertFalse(links - allowed, f"{name} の公開URLを確認してください。")
                if name == "README.md":
                    self.assertIn(demo, links)
                    self.assertEqual({link for link in links if "?layer=" in link}, layer_links)

    def test_reject_swaps_before_pinning(self):
        original = self.root / "pin.json"
        tiles.write_json(original, self.config)
        output = self.root / "new"
        name = self.ids[0]
        for field, value in (("name", "浸水継続時間"), ("hazard", "津波"), ("unit", "h"),
                             ("tile_type", "palette"), ("factor", .001), ("offset", 1), ("decode_unit", "min")):
            with self.subTest(field=field):
                meta = json.loads(json.dumps(self.meta))
                if field == "tile_type":
                    meta["datapng"] = {"tile_type": value}
                    meta["legend"] = {"unit": "m", "indicator": meta["indicator"]}
                elif field in ("factor", "offset", "decode_unit"):
                    meta["datapng"]["numeric"]["unit" if field == "decode_unit" else field] = value
                else:
                    meta["indicator"][field] = value
                argv = ["pages_tiles.py", "prepare", "tiles-2027-01-02.1", str(self.root),
                        str(output), "--layers", name]
                with (patch.object(tiles, "CONFIG", original), patch.object(sys, "argv", argv),
                      patch.object(tiles, "metadata", return_value=meta),
                      self.assertRaisesRegex(ValueError, f"{name}.*期待値.*実際の値")):
                    tiles.main()
                self.assertEqual(tiles.read_json(original), self.config)
                self.assertFalse(output.exists())

    def test_reject_incomplete_release_requirements(self):
        name = self.ids[0]
        for field, value in (("indicator", ""), ("unit", None), ("tile_type", "png"), ("factor", 0),
                             ("offset", False), ("points", []), ("points", [[95]]), ("points", [[95, "42"]])):
            with self.subTest(field=field):
                tiles.write_json(tiles.SPECS, {name: {**self.spec, field: value}})
                with self.assertRaisesRegex(ValueError, name):
                    tiles.specifications([name])

    def test_unknown_layer_cannot_be_pinned(self):
        with self.assertRaisesRegex(ValueError, "local-only"):
            tiles.prepare(self.root, self.root / "new", self.config["tag"], ["local-only"])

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

    def test_reject_contradictory_scenarios_in_pinned_index(self):
        path = self.bundle / tiles.INDEX
        index = tiles.read_json(path)
        row = index["datasets"][0]["metadata"]
        row["indicator"]["scenario"] = "計画規模（洪水）"
        row["forcing"] = {"scenario": "想定最大規模"}
        tiles.write_json(path, index)
        self.config["datasets_sha256"] = tiles.digest(path)
        with self.assertRaisesRegex(ValueError, "SCENARIO=.*計画規模.*FORCING_SCENARIO=.*想定最大規模"):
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
