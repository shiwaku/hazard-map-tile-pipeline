"""XYZ → 可逆WebPのPMTiles。配信ファイルだけから座標・数値・凡例を確認する。"""

import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image
from pmtiles.reader import MemorySource, Reader
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import write

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import pages_tiles
from pack_pmtiles import archive_header, archive_metadata, encode, pack
from validate_tiles import main as validate_tiles


class CoverageTests(unittest.TestCase):
    def make_layer(self, folder, kind, case):
        dp = {"tile_type": kind}
        if kind == "numeric":
            dp["numeric"] = {"factor": 1, "offset": 0, "unit": "m", "value_min": 1, "value_max": 1}
        else:
            dp["legend"] = "legend.json"
            legend = {"unit": "m", "items": [{"title": "対象", "r": 0, "g": 0, "b": 1}]}
            (folder / "legend.json").write_text(json.dumps(legend))
        meta = {"format": "png", "tiles": [], "minzoom": 1, "maxzoom": 2,
                "bounds": [90, 0, 180, 66], "center": [95, 42, 2], "datapng": dp}
        if case in ("partial", "point-transparent", "sparse"):
            meta["bounds"][0] = 0
        (folder / "tiles.json").write_text(json.dumps(meta))
        (folder / "1/1").mkdir(parents=True)
        opaque = Image.new("RGBA", (256, 256), (0, 0, 1, 255))
        opaque.save(folder / "1/1/0.png")
        if case in ("partial", "point-transparent"):
            (folder / "2/2").mkdir(parents=True)
            opaque.save(folder / "2/2/1.png")
        if case in ("missing", "partial"):
            return
        x = 4 if case == "out-of-range" else 3
        y = 3 if case == "south" else 1
        (folder / f"2/{x}").mkdir(parents=True)
        if case in ("transparent", "point-transparent"):
            opaque = Image.new("RGBA", (256, 256))
        if case == "point-transparent":
            opaque.putpixel((0, 0), (0, 0, 1, 255))
        opaque.save(folder / f"2/{x}/{y}.png")

    def unchecked_archive(self, folder, target, **changes):
        # 別の環境で作った不正なファイルを想定し、pack の検査を通さずに書く。
        meta = archive_metadata(folder)
        meta.update(changes)
        tiles = []
        for path in folder.glob("*/*/*.png"):
            xyz = tuple(map(int, path.relative_to(folder).with_suffix("").parts))
            tiles.append((zxy_to_tileid(*xyz), xyz, path))
        with write(target) as writer:
            for tile in sorted(tiles):
                writer.write_tile(*encode(tile))
            writer.finalize(archive_header(meta), meta)

    def test_prepare_uses_independent_spec_before_pinning(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "river/tiles"
            folder.mkdir(parents=True)
            self.make_layer(folder, "numeric", "normal")
            meta = pages_tiles.read_json(folder / "tiles.json")
            meta["indicator"] = {"hazard": "洪水", "name": "浸水深", "unit": "m"}
            pages_tiles.write_json(folder / "tiles.json", meta)
            pack(folder, root / "river.pmtiles")
            spec = {"hazard": "洪水", "indicator": "浸水深", "unit": "m", "tile_type": "numeric",
                    "factor": 1, "offset": 0, "points": [[95, 42]]}
            path = root / "layers.json"
            with patch.object(pages_tiles, "SPECS", path):
                for change in ({"indicator": "浸水継続時間"}, {"tile_type": "palette"},
                               {"factor": .01}, {"hazard": "津波"}):
                    pages_tiles.write_json(path, {"river": {**spec, **change}})
                    with self.assertRaisesRegex(ValueError, "river.*期待値.*実際の値"):
                        pages_tiles.prepare(root, root / "release", "tiles-2026-12-30.1", ["river"])
                    self.assertFalse((root / "release").exists())
                pages_tiles.write_json(path, {"river": spec})
                bundle = root / "release"
                config = pages_tiles.prepare(root, bundle, "tiles-2026-12-30.1", ["river"])
                self.assertEqual(pages_tiles.verify(config, bundle), pages_tiles.assets(config))

    def test_scenario_mismatch_in_existing_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "river/tiles"
            folder.mkdir(parents=True)
            self.make_layer(folder, "numeric", "normal")
            info = {"indicator": {"hazard": "洪水", "name": "浸水深", "unit": "m", "scenario": "計画規模"},
                    "forcing": {"scenario": "想定最大規模"}}
            target = root / "river.pmtiles"
            self.unchecked_archive(folder, target, **info)
            with self.assertRaisesRegex(ValueError, "計画規模.*想定最大規模"):
                pages_tiles.metadata(target)
            path = folder / "tiles.json"
            pages_tiles.write_json(path, {**pages_tiles.read_json(path), **info})
            with redirect_stdout(StringIO()) as log:
                self.assertEqual(validate_tiles([str(folder)]), 1)
            self.assertIn("想定規模が矛盾", log.getvalue())

    def test_maxzoom_at_every_boundary(self):
        for kind in ("numeric", "palette"):
            for case, message in (("normal", None), ("sparse", None), ("missing", "最大ズーム"),
                                  ("transparent", "有効画素"), ("south", "bounds"),
                                  ("out-of-range", "XYZ"), ("partial", "既知の有効地点"),
                                  ("point-transparent", "既知の有効地点")):
                with self.subTest(kind=kind, case=case), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    folder = root / "sample/tiles"
                    folder.mkdir(parents=True)
                    self.make_layer(folder, kind, case)
                    target = root / "sample.pmtiles"
                    points = [] if case == "transparent" else [(95, 42)]
                    options = ["--point", "95", "42"] if points else []
                    with redirect_stdout(StringIO()) as log:
                        status = validate_tiles([str(folder), *options])
                    if message is None:
                        self.assertEqual(status, 0, log.getvalue())
                        meta = pack(folder, target, points=points)
                        self.assertEqual(pages_tiles.metadata(target, points=points), meta)
                        continue
                    self.assertEqual(status, 1)
                    self.assertIn(message, log.getvalue())
                    self.assertIn("sample", log.getvalue())
                    with self.assertRaisesRegex(ValueError, message):
                        pack(folder, target, points=points)
                    self.assertFalse(target.exists())
                    if case != "out-of-range":  # PMTiles は範囲外の XYZ を符号化できない。
                        self.unchecked_archive(folder, target)
                        with self.assertRaisesRegex(ValueError, message):
                            pages_tiles.metadata(target, points=points)


class PackedTiles(unittest.TestCase):
    def test_reject_inconsistent_metadata(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            depth = {"hazard": "洪水", "name": "浸水深", "representation": "quantity", "unit": "m"}
            meta = {"format": "png", "tiles": [], "datapng": {"tile_type": "palette"}}
            tj, legend = folder / "tiles.json", folder / "legend.json"
            tj.write_text(json.dumps(meta), encoding="utf-8")
            legend.write_text(json.dumps({"items": []}), encoding="utf-8")
            self.assertNotIn("indicator", archive_metadata(folder))  # 従来の形式
            meta["indicator"] = depth
            tj.write_text(json.dumps(meta), encoding="utf-8")
            for unit, name in (("min", "浸水深"), ("m", "基準水位")):
                legend.write_text(json.dumps({"unit": unit, "indicator": {**depth, "name": name}}),
                                  encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "指標または単位"):
                    archive_metadata(folder)
            legend.write_text(json.dumps({"unit": "m", "indicator": depth}), encoding="utf-8")
            self.assertEqual(archive_metadata(folder)["legend"]["indicator"], depth)
            meta["datapng"] = {"tile_type": "numeric", "numeric": {"unit": "h"}}
            tj.write_text(json.dumps(meta), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "指標または単位"):
                archive_metadata(folder)

    def test_reject_contradictions_in_older_tilejson(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            path = folder / "tiles.json"
            indicator = {"hazard": "津波", "name": "浸水開始時間", "unit": "分",
                         "time_reference": "水面変動発生から"}
            meta = {"format": "png", "tiles": [], "mlit": {"field": "浸水開始時間"},
                    "datapng": {"tile_type": "numeric", "numeric": {"unit": "分"}, "value_field": "浸水開始時間"}}
            for change in ({"name": "浸水継続時間"}, {"time_reference": "発災から"}, {"time_reference": ""},
                           {"unit": "h"}):
                meta["indicator"] = {**indicator, **change}
                path.write_text(json.dumps(meta), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "浸水開始時間"):
                    archive_metadata(folder)
            del meta["mlit"]
            meta["indicator"] = {"hazard": "洪水", "name": "浸水継続時間", "unit": "分", "scenario": "計画規模"}
            meta["forcing"] = {"scenario": "想定最大規模"}
            path.write_text(json.dumps(meta), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "計画規模.*想定最大規模"):
                archive_metadata(folder)

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "output"
            site = Path(tmp) / "site"
            # RGBの各バイト、有効なゼロ、透明部分の非ゼロRGBを保持する。
            image = Image.new("RGBA", (256, 256), (1, 2, 3, 0))
            image.putpixel((0, 0), (0, 0, 0, 255))
            image.putpixel((1, 0), (0, 40, 230, 255))
            image.putpixel((2, 0), (255, 0, 1, 255))
            indicator = {"hazard": "洪水", "name": "浸水深", "representation": "quantity", "unit": "m"}
            legend = {"unit": "m", "indicator": indicator,
                      "items": [{"title": "テスト", "r": 0, "g": 40, "b": 230}]}
            numeric = {"factor": 0.0001, "offset": 0, "unit": "m"}
            forcing = {"scenario": "想定最大規模", "region": "⑥北陸", "duration_hr": 48,
                       "area_km2": None, "rainfall_mm": 860, "source": "https://example.org/map.pdf"}
            for kind in ("numeric", "palette"):
                folder = output / kind / "tiles"
                (folder / "9/450").mkdir(parents=True)
                image.save(folder / "9/450/201.png")
                image.save(folder / "9/450/202.png")
                dp = {"tile_type": kind}
                if kind == "numeric":
                    dp["numeric"] = numeric
                else:
                    dp["legend"] = "legend.json"
                    (folder / "legend.json").write_text(json.dumps(legend))
                meta = {
                    "name": "名古屋市", "format": "png", "scheme": "xyz",
                    "tiles": ["./{z}/{x}/{y}.png"], "minzoom": 9, "maxzoom": 9,
                    "bounds": [136.7, 35.0, 137.1, 35.5], "center": [136.9, 35.15, 9],
                    "attribution": "テスト用", "datapng": dp, "forcing": forcing, "indicator": indicator,
                }
                (folder / "tiles.json").write_text(json.dumps(meta))
            subprocess.run([sys.executable, ROOT / "tools/pack_pmtiles.py", output, site], check=True)
            self.assertEqual({f.name for f in site.iterdir()},
                             {"datasets.json", "numeric.pmtiles", "palette.pmtiles"})
            index = json.loads((site / "datasets.json").read_text(encoding="utf-8"))
            self.assertEqual([e["id"] for e in index["datasets"]], ["numeric", "palette"])
            for entry in index["datasets"]:
                reader = Reader(MemorySource((site / entry["pmtiles"]).read_bytes()))
                header = reader.header()
                self.assertEqual(header["tile_type"], TileType.WEBP)
                self.assertEqual(header["tile_compression"], Compression.NONE)
                self.assertEqual(header["addressed_tiles_count"], 2)
                self.assertEqual(header["min_lon_e7"], 1367000000)
                self.assertEqual(header["center_lat_e7"], 351500000)
                self.assertEqual(entry["metadata"], reader.metadata())
                self.assertEqual(reader.metadata()["forcing"], forcing)
                self.assertEqual(reader.metadata()["indicator"], indicator)
                self.assertNotIn("tiles", reader.metadata())
                if entry["id"] == "numeric":
                    self.assertEqual(reader.metadata()["datapng"]["numeric"], numeric)
                else:
                    self.assertEqual(reader.metadata()["legend"], legend)
                self.assertIsNone(reader.get(9, 450, 200))
                for y in (201, 202):
                    data = reader.get(9, 450, y)
                    self.assertEqual(data[12:16], b"VP8L")
                    with Image.open(BytesIO(data)) as packed:
                        self.assertEqual(packed.convert("RGBA").tobytes(), image.tobytes())


if __name__ == "__main__":
    unittest.main()
