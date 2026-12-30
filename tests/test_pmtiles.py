"""XYZ → 可逆WebPのPMTiles。配信ファイルだけから座標・数値・凡例を確認する。"""

import json
import subprocess
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

from PIL import Image
from pmtiles.reader import MemorySource, Reader
from pmtiles.tile import Compression, TileType

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from pack_pmtiles import archive_metadata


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
                    "bounds": [136.7, 35.0, 137.1, 35.3], "center": [136.9, 35.15, 9],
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
