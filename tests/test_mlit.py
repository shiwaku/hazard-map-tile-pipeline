"""公開仕様に基づく最小のメッシュから、標準入力の判定・取込・タイル化を検査する。"""

import contextlib
import csv
import io
import json
import math
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from osgeo import gdal, ogr, osr
from PIL import Image
from pmtiles.reader import MemorySource, Reader

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import inspect_inputs
import mlit_mesh

gdal.UseExceptions()
ogr.UseExceptions()
osr.UseExceptions()

# 共通編の1/200メッシュ。期待座標は読取コードとは独立に用意する。
CODE = "473075352180185"
P = (130.69906250, 31.94916667, 130.69912500, 31.94916667,
     130.69912500, 31.94920833, 130.69906250, 31.94920833)
NEXT = "473075352181185"
Q = (130.69906250, 31.94920833, 130.69912500, 31.94920833,
     130.69912500, 31.94925000, 130.69906250, 31.94925000)
XY = [f"P{i}{axis}" for i in range(1, 5) for axis in ("経度", "緯度")]
DEPTH = ["地盤高", "浸水深", "流速"]
TIME = ["浸水開始時間", "最大浸水深", "最大浸水深発生時間", "0.50m排水時間", "0.30m排水時間",
        "0.05m排水時間", "0.01m排水時間", "0.50m浸水継続時間", "最大流速", "X方向最大流速", "Y方向最大流速"]
FIRST = [CODE, -1, 0.061, "", *P]
SECOND = [NEXT, 1, 0, "", *Q]


def write_table(path, columns, records, *, encoding="cp932", count=None, title="浸水メッシュ数"):
    with path.open("w", newline="", encoding=encoding) as dst:
        csv.writer(dst).writerows([[title], [len(records) if count is None else count],
                                   ["メッシュコード", *columns, *XY], *records])


def make_shape(path, epsg=6668, coords=P, code=CODE):
    ref = osr.SpatialReference()
    ref.ImportFromEPSG(epsg)
    with ogr.GetDriverByName("ESRI Shapefile").CreateDataSource(str(path)) as ds:
        layer = ds.CreateLayer(path.stem, ref, ogr.wkbPolygon, options=["ENCODING=CP932"])
        for key, kind in [("MESH", ogr.OFTInteger64), ("標高", ogr.OFTReal), ("浸水深", ogr.OFTReal),
                          ("浸水ランク", ogr.OFTInteger)]:
            layer.CreateField(ogr.FieldDefn(key, kind))
        feature = ogr.Feature(layer.GetLayerDefn())
        for i, value in enumerate([int(code), 7.2, 0.061, 6]):
            feature.SetField(i, value)
        points = list(zip(coords[::2], coords[1::2]))
        ring = ogr.Geometry(ogr.wkbLinearRing)
        for pt in [*points, points[0]]:
            ring.AddPoint_2D(*pt)
        geom = ogr.Geometry(ogr.wkbPolygon)
        geom.AddGeometry(ring)
        feature.SetGeometry(geom)
        layer.CreateFeature(feature)


class MeshTests(unittest.TestCase):
    def test_all_divisions(self):
        for code, division in [("54382343", 1), ("543823431", 2), ("5438234312", 4), ("54382343123", 8)]:
            self.assertEqual(mlit_mesh.decode(code).division, division)
        for digits, expected in [(2, [10, 20, 40, 80, 25, 50, 100]),
                                 (3, [None, 200, 400, 800, 250, 500, 1000])]:
            for marker, div in enumerate(expected, 1):
                if div:
                    code = "54382343" + str(marker) + str(div - 1).zfill(digits) * 2
                    cell = mlit_mesh.decode(code)
                    self.assertEqual(cell.division, div)
                    self.assertEqual(cell.corners()[2], mlit_mesh.decode("54382343").corners()[2])

    def test_invalid_codes(self):
        for code in ("ABCDE", "543823430", "543823431234", "5438234300000", "5438234322000",
                     "543823432001200", "54388343", "543823431000000", "４７３０７５３５"):
            with self.subTest(code=code), self.assertRaises(ValueError):
                mlit_mesh.decode(code)

    def test_corners(self):
        corners = list(zip(P[::2], P[1::2]))
        self.assertEqual(mlit_mesh.check_corners(CODE, corners).division, 200)
        backwards = corners[2::-1] + [corners[3]]
        self.assertEqual(mlit_mesh.check_corners(CODE, backwards, shape=True).division, 200)
        for bad in (backwards, corners[1:] + corners[:1], [corners[i] for i in (0, 2, 1, 3)]):
            with self.assertRaisesRegex(ValueError, CODE):
                mlit_mesh.check_corners(CODE, bad)
        with self.assertRaisesRegex(ValueError, CODE):
            mlit_mesh.check_corners(CODE, [corners[i] for i in (0, 2, 1, 3)], shape=True)


class InputTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "data"
        self.src.mkdir()
        self.out = self.root / "inspect"
        self.depth = self.src / "MAXALL.CSV"
        write_table(self.depth, DEPTH, [FIRST, SECOND])

    def inspect(self, filename="MAXALL.CSV", hazard="洪水", *options):
        args = [str(self.src), "--dataset-id", "test", "--mlit-file", filename, "-o", str(self.out),
                "--indicator", hazard, "", "", "", "", "", "", *options]
        with contextlib.redirect_stdout(io.StringIO()):
            inspect_inputs.main(args)
        return json.loads((self.out / "inputs.json").read_text(encoding="utf-8"))

    def test_four_hazards(self):
        for hazard in ("洪水", "内水", "高潮", "津波"):
            with self.subTest(hazard=hazard):
                result = self.inspect("MAXALL.CSV", hazard)
                self.assertEqual(result["indicator"]["hazard"], hazard)
                self.assertEqual(result["decisions"]["num_factor"], .001)
                self.assertEqual(result["decisions"]["mesh_side_m"], 5)
                self.assertEqual(result["decisions"]["srs"], "EPSG:6668")
                self.assertEqual(result["mlit"]["counts"], {"MAXALL.CSV": 2})
                self.assertEqual(result["files"][0]["checked"]["minimum"], 0)
                self.assertEqual(result["files"][0]["checked"]["maximum"], .061)

    def test_time_meaning_and_null(self):
        path = self.src / "MAXALL_TIME.CSV"
        write_table(path, TIME, [[CODE, "", .5, "", "", "", "", "", 0, 2, "", "", *P],
                                 [NEXT, "", .49, "", "", "", "", "", "", 1, "", "", *Q]])
        for hazard in ("洪水", "内水", "高潮"):
            data = self.inspect(path.name, hazard)
            self.assertEqual(data["decisions"]["num_factor"], 1)
            self.assertEqual(data["decisions"]["num_unit"], "分")
            self.assertEqual(data["files"][0]["checked"]["null"], 1)
            self.assertEqual(data["files"][0]["checked"]["valid"], 1)
            self.assertEqual(data["files"][0]["checked"]["minimum"], 0)
        self.assertEqual(self.inspect(path.name, "高潮", "--value-field", "最大流速")["indicator"]["unit"], "m/s")
        with self.assertRaisesRegex(SystemExit, "津波"):
            self.inspect(path.name, "津波")
        write_table(path, TIME, [[CODE, "", 1.5, *([""] * 9), *P]])
        self.assertEqual(self.inspect(path.name, "津波")["decisions"]["value_field"], "最大浸水深")
        with self.assertRaisesRegex(SystemExit, "VALUE_FIELD"):
            self.inspect(path.name, "津波", "--value-field", "浸水開始時間")
        with self.assertRaisesRegex(SystemExit, "浸水継続時間"):
            self.inspect(path.name, "洪水")

    def test_single_cell_extent(self):
        # 商が整数の直前・直後に丸まる経緯度でも1セルは1画素。
        for tail in ("", "4", "44", "444", "10000", "20000", "50000", "30000",
                     "60000", "40000", "70000", "2000000", "5000000", "3000000",
                     "6000000", "4000000", "7000000"):
            code = "53394567" + tail
            cell = mlit_mesh.decode(code)
            coords = [round(x, 8) for pt in cell.corners() for x in pt]
            write_table(self.depth, DEPTH, [[code, 0, 2, "", *coords]])
            result = self.inspect()
            d = result["decisions"]
            with self.subTest(code=code):
                self.assertEqual(d["grid_size"], [1, 1])
                self.assertEqual(d["mesh_side_m"], 1000 / cell.division)
                self.assertIsNotNone(d["grid_bounds"])

    def test_cases(self):
        write_table(self.src / "CASE001_TIME.CSV", TIME, [[CODE, 12, .51, 25, *([""] * 8), *P]])
        obj = self.inspect("CASE001_TIME.CSV", "津波")
        self.assertEqual(obj["indicator"]["time_reference"], "水面変動発生から")
        self.assertEqual(obj["files"][0]["checked"]["minimum"], 12)
        write_table(self.src / "BP00001_00060m.CSV", DEPTH, [[CODE, 0, .5, 2.5, *P]])
        obj = self.inspect("BP00001_00060m.CSV", "洪水", "--value-field", "流速")
        self.assertEqual(obj["files"][0]["checked"]["minimum"], 2.5)
        with self.assertRaisesRegex(SystemExit, "ファイル名"):
            self.inspect("BP00001_00060m.CSV", "津波")

    def test_highestwl(self):
        # 解析メッシュの間隔を地盤高メッシュの基準水位に流用しない。
        (self.src / "METADATA.CSV").write_text(
            "識別情報,地理境界ボックス,JGD2024\n配布情報,メッシュサイズ（その他データ）,25m\n", encoding="cp932")
        write_table(self.src / "HIGHESTWL.CSV", ["基準水位（ｍ）", "フルード数"], [[CODE, 5.1, 1.5, *P]],
                    title="危険区域等メッシュ数", encoding="utf-8-sig")
        data = self.inspect("HIGHESTWL.CSV", "津波")
        self.assertEqual(data["decisions"]["value_field"], "基準水位")
        with self.assertRaisesRegex(SystemExit, "未対応"):
            self.inspect("HIGHESTWL.CSV", "洪水")

    def test_invalid_csv(self):
        for msg, columns, records, count in [
            ("列順", list(reversed(DEPTH)), [FIRST], 1),
            ("メッシュ数", DEPTH, [FIRST], 2),
            ("列が必要", DEPTH, [FIRST[:-1]], 1),
            ("不一致", DEPTH, [FIRST[:-1] + [32.0]], 1),
            ("重複", DEPTH, [FIRST, FIRST], 2),
            ("空欄", DEPTH, [[CODE, 0, 1, 1, *P]], 1),
            ("範囲外", DEPTH, [[CODE, 0, "NaN", "", *P]], 1),
            ("範囲外", DEPTH, [[CODE, 0, -1, "", *P]], 1),
            ("混在", DEPTH, [FIRST, ["47307535", 0, 1, "", 130.6875, 31.94166667,
                                      130.7, 31.94166667, 130.7, 31.95, 130.6875, 31.95]], 2),
        ]:
            with self.subTest(msg=msg):
                write_table(self.depth, columns, records, count=count)
                with self.assertRaisesRegex(SystemExit, msg):
                    self.inspect()
                self.assertFalse((self.out / "mlit.gpkg").exists())
                self.assertFalse((self.out / "inputs.json").exists())

    def test_incompatible_rainfall_is_rejected_during_inspection(self):
        forcing = ("--forcing", "想定最大規模", "北陸", "48", "unknown", "860", "https://example.com/rain", "")
        indicator = ("--indicator", "洪水", "", "", "", "", "")
        with self.assertRaisesRegex(SystemExit, "SCENARIO=.*計画規模.*FORCING_SCENARIO=.*想定最大規模"):
            self.inspect("MAXALL.CSV", "洪水", *indicator, "計画規模", *forcing)
        self.assertFalse((self.out / "inputs.json").exists())
        result = self.inspect("MAXALL.CSV", "洪水", *indicator, "想定最大規模（河川別）", *forcing)
        self.assertIsNone(result["forcing"]["area_km2"])
        self.assertEqual(result["forcing"]["rainfall_mm"], 860)
        self.assertEqual(result["indicator"]["scenario"], "想定最大規模（河川別）")

    def test_standard_labels_and_time_origin(self):
        path = self.src / "CASE001_TIME.CSV"
        write_table(path, TIME, [[CODE, 12, .51, 25, *([""] * 8), *P]])
        for label, origin in (("浸水継続時間", "発災から"), ("最大浸水深発生時間", ""),
                              ("浸水開始時間", "地震発生から"), ("浸水開始時間（発災から）", ""),
                            ("浸水開始時間（浸水継続時間）", ""), ("浸水開始時間（秒）", "")):
            with self.subTest(label=label, origin=origin), self.assertRaises(SystemExit) as cm:
                self.inspect(path.name, "津波", "--indicator", "津波", label, "", origin, "", "", "")
            message = str(cm.exception)
            self.assertIn("VALUE_FIELD='浸水開始時間'", message)
            if label != "浸水開始時間":
                self.assertIn(f"INDICATOR_NAME='{label}'", message)
            if origin:
                self.assertIn(f"TIME_REFERENCE='{origin}'", message)
                self.assertIn("水面変動発生から", message)
        for label in ("浸水開始時間（ケース１）", "浸水開始時間 (分)", "浸水開始時間（水面変動発生から）"):
            with self.subTest(label=label):
                result = self.inspect(path.name, "津波", "--indicator", "津波", label, "",
                                      "水面変動発生時から", "", "", "")
                self.assertEqual(result["indicator"]["name"], label)
                self.assertEqual(result["indicator"]["time_reference"], "水面変動発生時から")

    def test_prevent_cross_selection(self):
        for flags in (("--pattern", "MAXALL"), ("--value-field", "地盤高"), ("--value-kind", "rank"),
                      ("--unit", "分"), ("--mesh-size", "25"), ("--srs", "EPSG:6677")):
            with self.subTest(flags=flags), self.assertRaises(SystemExit):
                self.inspect("MAXALL.CSV", "洪水", *flags)
        with self.assertRaisesRegex(SystemExit, "相対パス"):
            self.inspect("../MAXALL.CSV")
        (self.src / "MAXALL_CONTOUR.SHP").touch()
        with self.assertRaisesRegex(SystemExit, "未対応"):
            self.inspect("MAXALL_CONTOUR.SHP")
        with self.assertRaisesRegex(SystemExit, "HAZARD_TYPE"):
            self.inspect("MAXALL.CSV", "地震")

    def test_match_metadata(self):
        folder = self.src / "MAXALL" / "MAXALL_CSV"
        folder.mkdir(parents=True)
        self.depth.rename(folder / self.depth.name)
        relative = "MAXALL/MAXALL_CSV/MAXALL.CSV"
        meta = self.src / "METADATA.CSV"
        text = ("識別情報,地理境界ボックス,JGD2024\n識別情報,単位名称,メートル\n"
                "配布情報,メッシュサイズ（浸水深（最大包絡）データ）,5m\n"
                "配布情報,メッシュ分割数（浸水深（最大包絡）データ）,200\n"
                "配布情報,メッシュ分割数（その他データ）,40\n")
        meta.write_text(text, encoding="cp932")
        info = self.inspect(relative)["mlit"]
        self.assertFalse(info["notes"])
        self.assertEqual(info["metadata"]["division"], "200")
        for old, new in [("5m", "10m"), ("200", "100"), ("メートル", "cm"), ("JGD2024", "不明")]:
            meta.write_text(text.replace(old, new), encoding="cp932")
            with self.subTest(new=new), self.assertRaisesRegex(SystemExit, "METADATA"):
                self.inspect(relative)
        # 失敗しても前回検査に合格したスナップショットに混入しない。
        with ogr.Open(str(self.out / "mlit.gpkg")) as source:
            self.assertEqual(source.GetLayer().GetFeatureCount(), 2)

    def test_shapefile_split(self):
        make_shape(self.src / "MAXALL_473075.SHP")
        (self.src / "MAXALL_TIME_473075.SHP").touch()
        (self.src / "MAXALL_CONTOUR.SHP").touch()
        make_shape(self.src / "MAXALL.SHP", epsg=4612)
        info = self.inspect("MAXALL_*.SHP")["mlit"]
        self.assertEqual({k.upper(): v for k, v in info["counts"].items()}, {"MAXALL_473075.SHP": 1})
        self.assertEqual(info["epsg"], 6668)
        info = self.inspect("MAXALL.SHP")["mlit"]
        self.assertEqual(info["epsg"], 4612)
        self.assertIn("旧測地系", " ".join(info["notes"]))
        with self.assertRaisesRegex(SystemExit, "測地系"):
            self.inspect("MAXALL.SHP", "洪水", "--srs", "EPSG:6668")
        make_shape(self.src / "MAXALL_47307535.SHP")
        with self.assertRaisesRegex(SystemExit, "分割版"):
            self.inspect("MAXALL_*.SHP")
        make_shape(self.src / "MAXALL_473076.SHP")
        with self.assertRaisesRegex(SystemExit, "分割ファイル名"):
            self.inspect("MAXALL_473076.SHP")

    def test_frequency(self):
        legend = str(ROOT / "colors/mlit-flood-frequency.json")
        for name in ("RISKMAP_ALL.CSV", "RISKMAP_Deeper0.5m.CSV", "RISKMAP_Deeper3.0m.CSV"):
            write_table(self.src / name, ["浸水頻度"], [[CODE, 7, *P]])
            data = self.inspect(name, "洪水", "--rankdef", legend)
            self.assertEqual(data["decisions"]["tile_type"], "palette")
            self.assertEqual(data["files"][0]["checked"]["codes"], {"7": 1})
            with self.assertRaisesRegex(SystemExit, "パレット"):
                self.inspect(name, "洪水", "--rankdef", legend, "--tile-type", "numeric")
            write_table(self.src / name, ["浸水頻度"], [[CODE, 8, *P]])
            with self.assertRaisesRegex(SystemExit, "コード"):
                self.inspect(name, "洪水", "--rankdef", legend)

    def test_archive(self):
        # 同じフォルダに別種のメッシュとコンターを置いても、指定したファイルだけが対象。
        (self.src / "MAXALL_TIME.CSV").write_text("別指標", encoding="utf-8")
        (self.src / "MAXALL_CONTOUR.SHP").touch()
        for directory in ("scripts", "tools", "colors"):
            shutil.copytree(ROOT / directory, self.root / directory)
        shutil.copytree(ROOT / "data/reference", self.src / "reference")
        legend = {"id": "start", "unit": "分", "ranks": [
            {"rank": 1, "min": 0, "max": 10, "title": "10分未満", "rgb": [0, 0, 1]},
            {"rank": 2, "min": 10, "title": "10分以上", "rgb": [0, 0, 2]}]}
        (self.root / "colors/start.json").write_text(json.dumps(legend), encoding="utf-8")
        write_table(self.src / "CASE001_TIME.CSV", TIME, [[CODE, 12, .51, 25, *([""] * 8), *P],
                                                         [NEXT, 9, .51, 25, *([""] * 8), *Q]])
        for name, field, extras in [
            ("flood", "MAXALL.CSV", ("SCENARIO=想定最大規模（河川別）\nFORCING_SCENARIO=想定最大規模\n"
             "FORCING_REGION=北陸\nFORCING_DURATION_HR=48\nFORCING_AREA_KM2=unknown\n"
             "FORCING_RAINFALL_MM=860\nFORCING_SOURCE=https://example.com/rain")),
            ("start", "CASE001_TIME.CSV", "HAZARD_TYPE=津波\nTILE_TYPE=palette\nRANK_DEF=colors/start.json"),
            ("risk", "RISKMAP_ALL.CSV", "RANK_DEF=colors/mlit-flood-frequency.json"),
            ("duration", "MAXALL_TIME.CSV", ""),
        ]:
            if name == "risk":
                write_table(self.src / field, ["浸水頻度"], [[CODE, 7, *P], [NEXT, 1, *Q]])
            if name == "duration":
                write_table(self.src / field, TIME, [
                    [CODE, "", .5, "", "", "", "", "", 0, 2, "", "", *P],
                    [NEXT, "", .49, "", "", "", "", "", "", 1, "", "", *Q]])
            conf = self.root / "grid.conf"
            conf.write_text(f"DATASET_ID={name}\nSRC_DIR=data\nHAZARD_TYPE=洪水\nMLIT_FILE={field}\n"
                            f"MIN_ZOOM=18\nMAX_ZOOM=18\nPROCESSES=1\n{extras}\n", encoding="utf-8", newline="\n")
            command = [shutil.which("bash") or "bash", "scripts/run_pipeline.sh", conf.name]
            result = subprocess.run(command, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    encoding="utf-8", errors="replace", check=False)
            self.assertEqual(result.returncode, 0, result.stdout)
            with gdal.Open(str(self.root / "output" / name / "work/value.tif")) as ds:
                self.assertEqual((ds.RasterXSize, ds.RasterYSize), (1, 2))

        # 同名ファイルでも津波は最大浸水深なので、洪水の中間結果で続行しない。
        with conf.open("a", encoding="utf-8", newline="\n") as dst:
            dst.write("HAZARD_TYPE=津波\n")
        changed = subprocess.run([*command, "--from", "2", "--to", "2"], cwd=self.root,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=False,
                                 encoding="utf-8", errors="replace")
        self.assertNotEqual(changed.returncode, 0)
        self.assertIn("入力検査時と異なります", changed.stdout)

        subprocess.run([sys.executable, "tools/pack_pmtiles.py", "output", "site"], check=True, cwd=self.root)
        for name, values in [("flood", (61, 0)), ("start", (2, 1)), ("risk", (7, 1)), ("duration", (0, None))]:
            archive = Reader(MemorySource((self.root / "site" / f"{name}.pmtiles").read_bytes()))
            meta = archive.metadata()
            self.assertEqual(meta["mlit"]["division"], 200)
            self.assertNotIn(str(self.src), json.dumps(meta, ensure_ascii=False))
            dst = self.root / "output" / name
            report = (dst / "inspect/report.md").read_text(encoding="utf-8")
            tilejson = json.loads((dst / "tiles/tiles.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["indicator"], tilejson["indicator"])
            if name == "flood":
                self.assertEqual(meta["datapng"]["numeric"]["factor"], 0.001)
                self.assertIn("想定最大規模（河川別）", report)
                self.assertEqual(meta["forcing"], tilejson["forcing"])
                self.assertIsNone(meta["forcing"]["area_km2"])
                self.assertEqual(meta["forcing"]["rainfall_mm"], 860)
            elif name == "duration":
                self.assertEqual(meta["datapng"]["numeric"]["unit"], "分")
                self.assertEqual(meta["datapng"]["numeric"]["factor"], 1)
            else:
                self.assertEqual(meta["indicator"], meta["legend"]["indicator"])
                if name == "start":
                    self.assertEqual(meta["indicator"]["name"], "浸水開始時間")
                    self.assertEqual(meta["indicator"]["time_reference"], "水面変動発生から")
                    self.assertIn("水面変動発生から", report)
                    self.assertIn("浸水開始時間", report)
                    self.assertEqual(meta["legend"], json.loads((dst / "tiles/legend.json").read_bytes()))
                codes = {int(item["value"], 16): item["rank"] for item in meta["legend"]["items"]}
            for coords, expected in zip((P, Q), values, strict=True):
                lon = (coords[0] + coords[2]) / 2
                lat = (coords[1] + coords[5]) / 2
                world = 256 * (1 << 18)
                x = int((lon + 180) / 360 * world)
                y = int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * world)
                blob = archive.get(18, x // 256, y // 256)
                if blob is None and expected is None:
                    continue
                self.assertEqual(blob[12:16], b"VP8L")
                with Image.open(io.BytesIO(blob)) as im:
                    r, g, b, alpha = im.convert("RGBA").getpixel((x % 256, y % 256))
                rgb = (r << 16) | (g << 8) | b
                if expected is None:
                    self.assertEqual(alpha, 0)
                    continue
                self.assertEqual(alpha, 255)
                self.assertEqual(codes[rgb] if name in ("risk", "start") else rgb, expected)


if __name__ == "__main__":
    unittest.main()
