"""国交省の参照表、面積・時間の一次補間、採用値の保持を検証する。"""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import design_rainfall as rain
from make_metadata import build_tilejson


class DesignRainfall(unittest.TestCase):
    def test_tables(self):
        surfaces = rain.load_table()
        self.assertEqual(len(surfaces), 15)
        self.assertEqual(sum(len(row) for table in surfaces.values() for row in table.values()), 2184)
        self.assertEqual(surfaces["⑬四国南部"][72][0], (1, 2237))
        self.assertEqual(surfaces["⑥北陸"][48][0], (1, 938))
        self.assertEqual(surfaces["⑮九州南東部"][72][0], (1, 1322))
        with self.assertRaisesRegex(ValueError, "面積順"):
            rain.curves([(1, "北海道北部", 1, 1, 125), (1, "北海道北部", 1, 28, 130)])
        with self.assertRaisesRegex(ValueError, "行数"):
            rain.curves([(1, "北海道北部", 1, 1, 125)])

    def test_interpolation(self):
        table = rain.load_table()["①北海道北部"]
        self.assertEqual(rain.reference_mm(table, .5, .5), 125)
        self.assertEqual(rain.reference_mm(table, 1, 42), 109)
        self.assertEqual(rain.reference_mm(table, 1.5, 42), (109 + 152.5) / 2)
        self.assertEqual(rain.reference_mm(table, 2.5, 56), (145 + 217 - 35 * 28 / 29) / 2)
        self.assertIsNone(rain.reference_mm(table, 73, 1))
        self.assertIsNone(rain.reference_mm(table, 24, 100000))

    def test_optional_and_validation(self):
        self.assertEqual(rain.check_forcing(*([""] * 6)), (None, []))
        fields = ["想定最大規模", "関東", "1", "125", "150", "https://example.org/map.pdf"]
        for i, bad in enumerate(["", "不明", "0", "NaN", "inf", "javascript:alert(1)"]):
            with self.subTest(i=i), self.assertRaises(ValueError):
                rain.check_forcing(*fields[:i], bad, *fields[i+1:])
        result, notes = rain.check_forcing(*fields)
        self.assertEqual(notes, [])
        self.assertEqual(result["region"], "⑤関東")
        self.assertEqual(result["area_km2"], 125)
        self.assertEqual(result["rainfall_mm"], 150)
        _, above = rain.check_forcing(*fields[:4], 151, fields[5])
        self.assertIn("150 mm", above[0])
        _, outside = rain.check_forcing(*fields[:3], 50000, 151, fields[5])
        self.assertIn("範囲外", outside[0])

    def test_scenario_compatibility(self):
        rain.check_scenarios("想定最大規模（複数河川の重ね合わせ）", "想定 最大 規模降雨")
        rain.check_scenarios("独自シミュレーション", "想定最大規模")
        rain.check_scenarios("計画規模", "")
        for layer, forcing in (("計画規模", "想定最大規模"), ("想定　最大規模（洪水）", "計画 規模降雨"),
                               ("計画降雨（流域全体）", "想定し得る最大規模の降雨")):
            with self.subTest(layer=layer), self.assertRaises(ValueError) as cm:
                rain.check_scenarios(layer, forcing)
            self.assertIn("SCENARIO=", str(cm.exception))
            self.assertIn("FORCING_SCENARIO=", str(cm.exception))
            self.assertIn("修正", str(cm.exception))

    def test_published_amount_not_replaced(self):
        forcing, notes = rain.check_forcing(
            "想定最大規模", "⑬四国南部", "24", "unknown", "1176", "https://example.org/map.pdf", "163")
        self.assertIsNone(forcing["area_km2"])
        self.assertEqual(forcing["rainfall_1h_mm"], 163)
        self.assertEqual(len(notes), 1)
        self.assertIn("160 mm", notes[0])
        inputs = {"dataset_id": "sample", "decisions": {
            "bounds": [133, 33, 134, 34], "min_zoom": 9, "max_zoom": 18,
            "tile_type": "palette", "value_kind": "rank", "value_field": "code", "mesh_label": "5m"}}
        self.assertNotIn("forcing", build_tilejson(inputs, "tiles", "png"))
        inputs.update(forcing=forcing, forcing_warnings=notes)
        meta = build_tilejson(inputs, "tiles", "png")
        self.assertEqual(meta["forcing"], forcing)
        self.assertNotIn("forcing_warnings", meta)
        inputs["indicator"] = {"hazard": "洪水", "name": "浸水深", "scenario": "計画規模"}
        with self.assertRaisesRegex(ValueError, "計画規模.*想定最大規模"):
            build_tilejson(inputs, "tiles", "png")


if __name__ == "__main__":
    unittest.main()
