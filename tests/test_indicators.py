"""指標の意味と数値・区分の全件検査。"""

import json
import sqlite3
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from check_category_coverage import represented
from check_hazard_samples import report
from check_ujigawa import differences, expected_tile, polygon_cells
from compare_tile_pairs import compare
from encode_numeric import encode
from inspect_inputs import (
    CategoryIndex,
    PolygonIndex,
    classify_value_kind,
    inspect_file,
    pick_value_field,
)
from rankdef import RankDef, load
from validate_tiles import main as validate_tiles
from value_checks import ValueAudit, indicator_metadata


def box(x, width=1):
    return ogr.CreateGeometryFromWkt(f"POLYGON (({x} 0, {x} 1, {x+width} 1, {x+width} 0, {x} 0))")


class IndicatorTests(unittest.TestCase):
    def setUp(self):
        self.legend = load(ROOT / "colors/water-depth-6rank.json")

    def test_avoid_coordinates_and_ambiguous_fields(self):
        data = {"経度": [135, 136], "緯度": [34, 35], "X1": [1, 2], "浸水深_m": [1, 2]}
        fields = [{"name": key, "type": "Real"} for key in data]
        self.assertEqual(pick_value_field(fields)[0], "浸水深_m")
        data["浸水時間"] = [1, 3]
        fields.append({"name": "浸水時間", "type": "Real"})
        with self.assertRaisesRegex(SystemExit, "複数.*浸水深_m.*浸水時間"):
            pick_value_field(fields)
        self.assertEqual(pick_value_field(fields, "浸水時間")[0], "浸水時間")
        fields = [{"name": key, "type": "Real"} for key in ["浸水深", "浸水時間"]]
        with self.assertRaisesRegex(SystemExit, "複数.*浸水深.*浸水時間"):
            pick_value_field(fields)
        fields[1]["name"] = "浸水深ﾗﾝｸ"
        self.assertEqual(pick_value_field(fields)[0], "浸水深")
        self.assertEqual(classify_value_kind("Integer", [0, 1, 2], "quantity")[0], "depth")

    def test_intervals_match_sql(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        sql = self.legend.classify_sql("value")
        for rank in self.legend.ranks:
            t = rank["min"]
            for v in [t - .0001, t, t + .0001]:
                with self.subTest(v=v):
                    expected = next((r["rank"] for r in self.legend.ranks
                                     if v >= r["min"] and (r["max"] is None or v < r["max"])), None)
                    self.assertEqual(self.legend.classify(v), expected)
                    actual = db.execute(f"SELECT {sql} FROM (SELECT ? AS value)", [v]).fetchone()[0]
                    self.assertEqual(actual, expected or 0)
        audit = ValueAudit("depth", "palette", self.legend, 1, 0)
        audit.add(Counter([-1, 0, .5]))
        with self.assertRaisesRegex(ValueError, "凡例の範囲外"):
            audit.finish()

    def test_zero_null_unreached(self):
        # 未到達を独立した有効コードで配る場合。透明な背景はここでは -1。
        legend = RankDef({"id": "test", "nodata_rank": -1, "ranks": [
            {"rank": 0, "title": "0分", "rgb": [0, 0, 0]},
            {"rank": 9, "title": "未到達", "rgb": [100, 100, 100]}]})
        check = ValueAudit("rank", "palette", legend, 1, 0)
        check.add(Counter([0, None, -1, 9]))
        result = check.finish()
        self.assertEqual(result["codes"], {0: 1, 9: 1})
        self.assertEqual((result["null"], result["nodata"]), (1, 1))
        self.assertEqual(legend.legend_json()["items"][1]["title"], "未到達")
        check = ValueAudit("rank", "palette", self.legend, 1, 0)
        check.add(Counter([0, 1, 2]))
        self.assertEqual(check.finish()["nodata"], 1)
        with self.assertRaisesRegex(ValueError, "数値PNG"):
            ValueAudit("rank", "numeric", self.legend, 1, 0)
        check.add(Counter([7, 7, 1.1]))
        with self.assertRaisesRegex(ValueError, r"未定義.*3 件.*7: 2"):
            check.finish()

    def test_unknown_category_after_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "features.shp")
            from osgeo import osr
            srs = osr.SpatialReference()
            srs.ImportFromEPSG(4326)
            with ogr.GetDriverByName("ESRI Shapefile").CreateDataSource(path) as data:
                layer = data.CreateLayer("features", srs, ogr.wkbPolygon)
                layer.CreateField(ogr.FieldDefn("rank", ogr.OFTInteger))
                for value in range(1, 8):
                    f = ogr.Feature(layer.GetLayerDefn())
                    f.SetField("rank", value)
                    f.SetGeometry(box(value))
                    layer.CreateFeature(f)
            with self.assertRaisesRegex(ValueError, "未定義.*7: 1"):
                inspect_file(path, "rank", "rank", sample_limit=2, legend=self.legend)

    def test_numeric_range_rounding_and_precision(self):
        check = ValueAudit("depth", "numeric", self.legend, .01, 0)
        check.add(Counter([0, .0001, .4999, .5, .5001, None]))
        report = check.finish()
        self.assertEqual(report["valid"], 5)
        self.assertEqual(report["positive_to_zero"], 1)
        self.assertEqual(report["rank_changes"], 1)
        for v in [2**23, -2**23 - 1, -9999, float("nan"), float("inf")]:
            check = ValueAudit("depth", "numeric", None, 1, 0)
            check.add(Counter([v]))
            with self.assertRaisesRegex(ValueError, "範囲外"):
                check.finish()
        with self.assertRaisesRegex(ValueError, "実数型"):
            ValueAudit("depth", "numeric", None, 1, 2**53).add(Counter([2**53 + 1]))
        check = ValueAudit("depth", "numeric", None, 1, 0)
        check.add(Counter([-2**23, 2**23 - 1, 0]))
        self.assertEqual(check.finish()["valid"], 3)
        with self.assertRaisesRegex(ValueError, "NUM_FACTOR"):
            ValueAudit("depth", "numeric", None, 0, 0)

    def test_encode_rejects_overflow_before_integer_cast(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = str(Path(tmp) / "source.tif")
            dst = str(Path(tmp) / "encoded.tif")
            with gdal.GetDriverByName("GTiff").Create(src, 1, 1, 1, gdal.GDT_Float32) as raster:
                raster.GetRasterBand(1).Fill(2**24)
            for factor in (1, 1e-20):
                with self.assertRaisesRegex(ValueError, "24ビット範囲外"):
                    encode(src, dst, factor, 0)
            with self.assertRaisesRegex(ValueError, "正の有限値"):
                encode(src, dst, 0, 0)

    def test_indicator_optional_for_old_data(self):
        empty = [""] * 7
        self.assertIsNone(indicator_metadata(*empty, representation="quantity", unit="m"))
        with self.assertRaisesRegex(ValueError, "INDICATOR_NAME"):
            indicator_metadata(*empty, representation="category", unit="")
        with self.assertRaisesRegex(ValueError, "URL"):
            indicator_metadata("津波", "浸水開始時間", "", "", "", "bad", "",
                               representation="rank", unit="min")
        with self.assertRaisesRegex(ValueError, "UNIT_STATUS"):
            indicator_metadata("地震", "震度", "inferred", "", "", "", "",
                               representation="quantity", unit="")

    def test_overlap_is_not_order(self):
        index = CategoryIndex()
        self.addCleanup(index.close)
        index.add(box(0), "first", 1)
        index.add(box(1), "second", 1)  # 辺で接する
        with self.assertRaisesRegex(ValueError, "重複.*first"):
            index.add(box(.25, .25), "other", 1)
        with self.assertRaisesRegex(ValueError, "重複"):
            index.add(box(0), "first", 2)

    def test_overlap_checks_interiors_not_just_bounds(self):
        index = PolygonIndex()
        self.addCleanup(index.close)
        index.add(ogr.CreateGeometryFromWkt("POLYGON ((0 0,0 2,2 0,0 0))"), "input", 1, 1.50)
        index.add(ogr.CreateGeometryFromWkt("POLYGON ((2 2,0 2,2 0,2 2))"), "input", 2, 2.50)
        index.add(box(2), "input", 3, 2.5)
        with self.assertRaisesRegex(ValueError, "値が競合.*1.5"):
            index.add(box(.25, .5), "input", 4, 2.5)

    def test_ujigawa_mesh_retains_parts_and_holes(self):
        shape = ogr.CreateGeometryFromWkt(
            "MULTIPOLYGON (((0 0,0 3,3 3,3 0,0 0),(1 1,2 1,2 2,1 2,1 1)),((4 0,5 0,5 1,4 1,4 0)))")
        scale = np.ones(2)
        cells = list(polygon_cells(shape, scale))
        expected = set(np.ndindex(3, 3)) - {(1, 1)} | {(4, 0)}
        self.assertCountEqual(cells, expected)
        diagonal = ogr.CreateGeometryFromWkt("POLYGON ((0 0,0 2,2 2,0 0))")
        with self.assertRaisesRegex(ValueError, "格子線"):
            list(polygon_cells(diagonal, scale))

    def test_ujigawa_compares_valid_and_transparent_pixels(self):
        # ZL1 の北東タイルで経緯度 0〜1 度のセルに入るのは左下の画素中心だけ。
        expected = expected_tile(np.array([[1]]), (0, 0), (1, 1), 1, 1, 0)
        self.assertEqual(np.argwhere(expected).tolist(), [[255, 0]])
        colors = np.array([[0, 0, 0], [1, 2, 3]])
        rgba = np.zeros((256, 256, 4), dtype=np.uint8)
        np.testing.assert_array_equal(differences(expected, rgba, colors), [1, 0, 0])
        rgba[255, 0] = [1, 2, 3, 255]
        np.testing.assert_array_equal(differences(expected, rgba, colors), [0, 0, 0])
        rgba[255, 0] = [1, 2, 4, 255]
        rgba[254, 0] = [1, 2, 3, 255]
        np.testing.assert_array_equal(differences(expected, rgba, colors), [0, 1, 1])

    def test_only_known_pixel_collisions_are_allowed(self):
        values = np.array([90., 90., 90., 90.])
        known = ((1, 2, 90),)
        with redirect_stdout(StringIO()) as log:
            for keys, ok in (([1, 1, 2, 3], True), ([1, 2, 3, 3], False),
                             ([1, 1, 2, 2], False), ([1, 1, 1, 1], False)):
                self.assertEqual(report("test", np.array(keys), values, values, 0, known), ok)
            changed = values + 1
            self.assertFalse(report("test", np.array([1, 1, 2, 3]), changed, changed, 0, known))
        self.assertIn("同値 3 件", log.getvalue())
        self.assertIn("想定外 2 件", log.getvalue())

    def test_nagoya_time_codes(self):
        legend = load(ROOT / "colors/nagoya-tsunami-start.json")
        codes = [10, 20, 30, 60, 90, 120, 240, 480, 720]
        check = ValueAudit("rank", "palette", legend, 1, 0)
        check.add(Counter(codes))
        self.assertEqual(check.finish()["valid"], 9)
        check.add(Counter([0]))
        with self.assertRaisesRegex(ValueError, "未定義"):
            check.finish()
        for item, lo, hi in zip(legend.legend_json()["items"], [0] + codes[:-1], codes, strict=True):
            self.assertEqual(item["title"], f"{lo}〜{hi}分")
            self.assertEqual(item["rank"], hi)
        with self.assertRaisesRegex(ValueError, "実数値の分類"):
            legend.classify_sql("value")

    def test_pairs_compare_alpha_and_class_independently(self):
        with tempfile.TemporaryDirectory() as tmp:
            numeric, palette = Path(tmp) / "n", Path(tmp) / "p"
            for folder, kind in [(numeric, "numeric"), (palette, "palette")]:
                (folder / "10/1").mkdir(parents=True)
                meta = {"bounds": [130, 31, 131, 32], "minzoom": 10, "maxzoom": 10, "scheme": "xyz",
                        "datapng": {"tile_type": kind, "numeric": {"unit": "m", "factor": .01, "offset": 0}}}
                (folder / "tiles.json").write_text(json.dumps(meta), encoding="utf-8")
            (palette / "legend.json").write_text(json.dumps(self.legend.legend_json()), encoding="utf-8")
            num = Image.new("RGBA", (256, 256))
            pal = Image.new("RGBA", (256, 256))
            for i, v in enumerate([49, 50, 51, 50, 50]):
                num.putpixel((i, 0), (0, 0, v, 255))
            for i, rank in enumerate([1, 2, 2, 1]):
                pal.putpixel((i, 0), (*self.legend.ranks[rank-1]["rgb"], 255))
            num.save(numeric / "10/1/2.png")
            pal.save(palette / "10/1/2.png")
            self.assertEqual(compare(numeric, palette)[10], {"tiles": 1, "pixels": 4, "rank": 1, "alpha": 1})

    def test_thin_region_without_pixel_centre(self):
        with gdal.GetDriverByName("MEM").Create("", 2, 1, 1) as raster:
            raster.SetGeoTransform((0, 1, 0, 1, 0, -1))
            raster.GetRasterBand(1).Fill(2)
            self.assertTrue(represented(box(0), 2, raster))
            self.assertFalse(represented(box(.01, .03), 2, raster))
            self.assertFalse(represented(box(0), 1, raster))

    def test_reject_tiny_inferred_geographic_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "grid.geojson"
            polygons = []
            for i in range(16):
                # ほぼ同じ経緯度に由来する差分を本来の辺長と混同しない。
                x, y = 136 + i * .0000003, 35 + i * .0000003
                coords = [[x, y], [x + .001, y], [x + .001, y + .001], [x, y + .001], [x, y]]
                polygons.append({"type": "Feature", "properties": {"depth": .34},
                                 "geometry": {"type": "Polygon", "coordinates": [coords]}})
            path.write_text(json.dumps({"type": "FeatureCollection", "features": polygons}))
            with self.assertRaisesRegex(ValueError, "代表辺長"):
                inspect_file(str(path))

    def test_empty_and_transparent(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(StringIO()):
            folder = Path(tmp)
            legend, meta = folder / "legend.json", folder / "tiles.json"
            legend.write_text(json.dumps(self.legend.legend_json()), encoding="utf-8")
            (folder / "0/0").mkdir(parents=True)
            for _ in range(2):
                for kind in ("numeric", "palette"):
                    meta.write_text(json.dumps({"minzoom": 0, "maxzoom": 0, "bounds": [90, 0, 180, 66],
                                               "datapng": {"tile_type": kind, "numeric": {"factor": 1, "offset": 0}}}))
                    self.assertEqual(validate_tiles([tmp]), 1)
                Image.new("RGBA", (256, 256)).save(folder / "0/0/0.png")


if __name__ == "__main__":
    unittest.main()
