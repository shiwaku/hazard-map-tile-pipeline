"""Step 1〜5 を合成した投影格子で実行し、元データから XYZ の期待値を直接求める。"""

import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr, osr
from PIL import Image

gdal.UseExceptions()
ogr.UseExceptions()
ROOT = Path(__file__).resolve().parents[1]
SIDE = 16
HOLE = (7, 8)
FACTOR = 0.0001
# 元の格子は南西を (0, 0) とし、東へ列、北へ行を数える。
CODES = (1 + np.arange(SIDE**2).reshape(SIDE, SIDE)) * 1000
CODES[0, 0:2] = (0, 1)  # 0 も 0.0001 も有効
CODES[HOLE[1], HOLE[0]] = -1
LEGEND = json.loads((ROOT / "colors/water-depth-6rank.json").read_text(encoding="utf-8"))["ranks"]


def crs(epsg):
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def make_grid(path, origin, step, epsg=2449, *, codes=None, as_integer=False, field="measure", encoding=None):
    with ogr.GetDriverByName("ESRI Shapefile").CreateDataSource(str(path)) as ds:
        options = [f"ENCODING={encoding}"] if encoding else []
        layer = ds.CreateLayer(path.stem, crs(epsg) if epsg else None, ogr.wkbPolygon, options=options)
        layer.CreateField(ogr.FieldDefn(field, ogr.OFTInteger if as_integer else ogr.OFTReal))
        for row, col in np.ndindex(CODES.shape):
            x, y = origin[0] + step * col, origin[1] + step * row
            ring = ogr.Geometry(ogr.wkbLinearRing)
            for a, b in [(0, 0), (0, 1), (1, 1), (1, 0), (0, 0)]:
                ring.AddPoint_2D(x + a * step, y + b * step)
            geom = ogr.Geometry(ogr.wkbPolygon)
            geom.AddGeometry(ring)
            feat = ogr.Feature(layer.GetLayerDefn())
            feat.SetGeometry(geom)
            if (col, row) != HOLE:
                value = codes(col, row) if codes is not None else CODES[row, col] / 10000
                feat.SetField(field, int(value) if as_integer else float(value))
            layer.CreateFeature(feat)


def expected_rgba(code, kind):
    valid = code >= 0
    if kind == "numeric":
        rgb = np.stack([(code >> shift) & 255 for shift in (16, 8, 0)], axis=-1)
    else:
        thresholds = [item["min"] for item in LEGEND[1:]]
        ranks = np.searchsorted(thresholds, code / 10000, side="right")
        rgb = np.asarray([item["rgb"] for item in LEGEND])[ranks]
    return np.dstack([np.where(valid[..., None], rgb, 0), 255 * valid]).astype("uint8")


def read_tiles(folder, zoom, *, exact=False):
    tiles = {}
    for path in (folder / str(zoom)).glob("*/*.png"):
        with Image.open(path) as image:
            tile = np.array(image.convert("RGBA"))
        # 完全透明な画素では RGB は不問。
        if not exact:
            tile[tile[:, :, 3] == 0] = 0
        tiles[int(path.parent.name), int(path.stem)] = tile
    return tiles


def pixel_indices(lon, lat, zoom):
    world = 256 * 2**zoom
    return (math.floor((lon + 180) / 360 * world),
            math.floor((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * world))


def expected_tiles(origin, step, zoom, kind):
    """VRT の範囲や中間ラスタを参照せず、画素中心を元の CRS に戻す。"""
    forward = osr.CoordinateTransformation(crs(2449), crs(4326))
    reverse = osr.CoordinateTransformation(crs(4326), crs(2449))
    left, bottom = origin
    west, south, east, north = forward.TransformBounds(
        left, bottom, left + SIDE * step, bottom + SIDE * step, 21
    )
    x0, y0 = pixel_indices(west, north, zoom)
    x1, y1 = pixel_indices(east, south, zoom)
    world = 256 * 2**zoom
    tiles = {}
    for x in range(x0 // 256, x1 // 256 + 1):
        for y in range(y0 // 256, y1 // 256 + 1):
            yy, xx = np.indices((256, 256))
            lon = (256 * x + xx.ravel() + 0.5) / world * 360 - 180
            lat = np.degrees(np.arctan(np.sinh(np.pi * (1 - 2 * (256 * y + yy.ravel() + 0.5) / world))))
            xy = np.asarray(reverse.TransformPoints(np.column_stack([lon, lat]).tolist()))
            i, j = np.floor((xy[:, :2] - origin) / step).astype(int).T
            mask = (0 <= i) & (i < SIDE) & (0 <= j) & (j < SIDE)
            codes = np.full(256**2, -1)
            codes[mask] = CODES[j[mask], i[mask]]
            if np.any(codes >= 0):
                tiles[x, y] = expected_rgba(codes.reshape(256, 256), kind)
    return tiles


class ProjectedGrid(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="projected-grid-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for sub in ("scripts", "tools", "colors"):
            shutil.copytree(ROOT / sub, self.root / sub)
        (self.root / "data").mkdir()

    def pipeline(self, kind, zoom, *settings, fail=False, start=1, end=None):
        conf = self.root / "grid.conf"
        conf.write_text("\n".join([
            f"DATASET_ID={kind}", "SRC_DIR=data", "VALUE_FIELD=measure", "VALUE_KIND=depth",
            f"TILE_TYPE={kind}", "RANK_DEF=colors/water-depth-6rank.json",
            f"NUM_FACTOR={FACTOR}", f"MIN_ZOOM={zoom - 1}", "PROCESSES=1", *settings, "",
        ]), encoding="utf-8", newline="\n")
        cmd = [shutil.which("bash") or "bash", "scripts/run_pipeline.sh", "grid.conf", "--from", str(start)]
        if end or fail:
            cmd.extend(["--to", str(end or start)])
        result = subprocess.run(cmd, check=False, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                encoding="utf-8", errors="replace")
        if fail:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            return result.stdout
        self.assertEqual(result.returncode, 0, result.stdout)
        return self.root / "output" / kind

    def check_grid(self, step, zoom, kind, origin, epsg=2449):
        make_grid(self.root / "data/grid.shp", origin, step, epsg)
        settings = ["SRC_SRS=EPSG:2449"] if epsg is None else []
        dst = self.pipeline(kind, zoom, *settings)
        with gdal.Open(str(dst / "work/value.tif")) as ds:
            self.assertEqual(ds.GetGeoTransform(), (origin[0], step, 0, origin[1] + SIDE * step, 0, -step))
            self.assertEqual((ds.RasterXSize, ds.RasterYSize), (SIDE, SIDE))
        tiles = dst / "tiles"
        tj = json.loads((tiles / "tiles.json").read_text(encoding="utf-8"))
        self.assertEqual(tj["name"], kind)
        self.assertEqual(tj["maxzoom"], zoom)
        self.assertTrue(130 < tj["bounds"][0] < 140 and 30 < tj["bounds"][1] < 40)
        expected = expected_tiles(origin, step, zoom, kind)
        actual = read_tiles(tiles, zoom)
        self.assertTrue(expected)
        self.assertEqual(actual.keys(), expected.keys())
        for key, tile in expected.items():
            np.testing.assert_array_equal(actual[key], tile, err_msg=str(key))
        # 低ズームは子タイルの 2 × 2 画素の右下と一致し、値を混ぜない。
        parents = {}
        for (x, y), tile in actual.items():
            parent = parents.setdefault((x // 2, y // 2), np.zeros_like(tile))
            i, j = (x % 2) * 128, (y % 2) * 128
            parent[j:j + 128, i:i + 128] = tile[1::2, 1::2]
        lower = read_tiles(tiles, zoom - 1)
        self.assertEqual(lower.keys(), {k for k, v in parents.items() if v.any()})
        for key, tile in lower.items():
            np.testing.assert_array_equal(tile, parents[key])

    def test_five_metre_numeric(self):
        self.check_grid(5, 18, "numeric", (-25000, -95000))

    def test_twenty_five_metre_numeric(self):
        self.check_grid(25, 15, "numeric", (-25000, -95000))

    def test_palette_with_offset_origin_and_explicit_crs(self):
        self.check_grid(5, 18, "palette", (-24998.75, -94999.5), epsg=None)

    def test_explicit_geographic_grid(self):
        make_grid(self.root / "data/grid.shp", (-25000, -95000), 5)
        dst = self.pipeline("numeric", 18, "RASTER_GRID=geographic", 'DATASET_NAME="浸水深（m）"')
        tj = json.loads((dst / "tiles/tiles.json").read_text(encoding="utf-8"))
        self.assertEqual(tj["name"], "浸水深（m）")
        with gdal.Open(str(dst / "work/value.tif")) as ds:
            self.assertEqual(ds.GetSpatialRef().GetAuthorityCode(None), "4326")
            self.assertAlmostEqual(ds.GetGeoTransform()[1], 0.225 / 3600)
        self.assertFalse((dst / "work/xyz.vrt").exists())

    def test_source_centres_on_finer_geographic_grid(self):
        # 元は5 mの投影格子。原点も間隔も異なる経緯度格子で中心の消失と値の違いを別々に数える。
        x0, y0 = -25000, -95000
        make_grid(self.root / "data/grid.shp", (x0, y0), 5)
        dst = self.pipeline("numeric", 18, "RASTER_GRID=geographic", "MESH_SIZE=2.5")
        tj = json.loads((dst / "tiles/tiles.json").read_text(encoding="utf-8"))
        self.assertEqual(tj["datapng"]["mesh_side_m"], 5)
        forward = osr.CoordinateTransformation(crs(2449), crs(4326))
        tiles = read_tiles(dst / "tiles", 18)
        changed = [0, 0]
        missing = [0, 0]
        centres = set()
        with gdal.Open(str(dst / "work/value.tif")) as raster:
            values = raster.ReadAsArray()
            x, dx, _, y, _, dy = raster.GetGeoTransform()
            for row, col in np.ndindex(CODES.shape):
                if CODES[row, col] == -1:
                    continue
                lon, lat, _ = forward.TransformPoint(x0 + (col + .5) * 5, y0 + (row + .5) * 5)
                rc = math.floor((lat - y) / dy), math.floor((lon - x) / dx)
                centres.add(rc)
                i, j = pixel_indices(lon, lat, 18)
                tile = tiles.get((i // 256, j // 256))
                px = tile[j % 256, i % 256] if tile is not None else (0, 0, 0, 0)
                png = int.from_bytes(bytes(px[:3]), "big", signed=True) if px[3] else None
                raw = round(float(values[rc]) / FACTOR) if values[rc] != -9999 else None
                for level, code in enumerate((raw, png)):
                    if code is None:
                        missing[level] += 1
                    elif code != CODES[row, col]:
                        changed[level] += 1
        self.assertEqual(len(centres), SIDE**2 - 1)
        self.assertEqual(missing, [0, 0])
        self.assertEqual(changed, [0, 0])

    def test_mixed_numeric_fields_preserve_fractions_in_either_order(self):
        forward = osr.CoordinateTransformation(crs(2449), crs(4326))
        for first, second in (("a", "b"), ("b", "a")):
            with self.subTest(integer=first):
                source = self.root / "data" / first
                source.mkdir()
                make_grid(source / f"{first}.shp", (-25000, -95000), 5,
                          codes=lambda col, row: 1 if col else 0, as_integer=True)
                make_grid(source / f"{second}.shp", (-24920, -95000), 5,
                          codes=lambda col, row: .75 if col else 0)
                dst = self.pipeline("numeric", 18, f"SRC_DIR=data/{first}", "VALUE_KIND=quantity",
                                    "NUM_FACTOR=0.01", "RANK_DEF=")
                with ogr.Open(str(dst / "work/prepared.gpkg")) as ds:
                    counts = Counter(f.GetField("_value") for f in ds.GetLayer())
                self.assertEqual(counts, {0: 32, .75: 239, 1: 239})
                with gdal.Open(str(dst / "work/value.tif")) as ds:
                    self.assertEqual(ds.GetGeoTransform(), (-25000, 5, 0, -94920, 0, -5))
                    values = ds.ReadAsArray()
                tiles = read_tiles(dst / "tiles", 18)
                meta = json.loads((dst / "tiles/tiles.json").read_text(encoding="utf-8"))
                num = meta["datapng"]["numeric"]
                for row, col in np.ndindex(SIDE, SIDE * 2):
                    expected = 1 if col < SIDE else .75
                    if col % SIDE == 0:
                        expected = 0
                    if (col % SIDE, row) == HOLE:
                        expected = None
                    raw = values[SIDE - 1 - row, col]
                    self.assertEqual(None if raw == -9999 else raw, expected, (col, row))
                    lon, lat, _ = forward.TransformPoint(-25000 + (col + .5) * 5, -95000 + (row + .5) * 5)
                    x, y = pixel_indices(lon, lat, 18)
                    pixel = tiles[x // 256, y // 256][y % 256, x % 256]
                    code = int.from_bytes(bytes(pixel[:3]), "big", signed=True)
                    decoded = code * num["factor"] + num["offset"] if pixel[3] else None
                    self.assertEqual(decoded, expected, (col, row))

    def test_dbf_encoding_is_per_file(self):
        for a, b in (("東", "西"), ("西", "東")):
            with self.subTest(cp932=a):
                source = self.root / "data" / f"原典 {a}"
                source.mkdir()
                cp932 = source / f"河川 {a}.shp"
                utf8 = source / f"河川 {b}.shp"
                make_grid(cp932, (-25000, -95000), 5, codes=lambda col, row: 1.5, field="浸水深", encoding="CP932")
                cp932.with_suffix(".cpg").unlink()  # LDID=0、文字コード指定なしの配布形態
                make_grid(utf8, (-24920, -95000), 5, codes=lambda col, row: 2.5, field="浸水深", encoding="UTF-8")
                settings = (f'SRC_DIR="data/原典 {a}"', "VALUE_FIELD=浸水深", "VALUE_KIND=quantity")
                dst = self.pipeline("numeric", 18, *settings, end=2)
                files = json.loads((dst / "inspect/inputs.json").read_bytes())["files"]
                self.assertEqual({Path(f["path"]).name: f["src_encoding"] for f in files},
                                 {cp932.name: "CP932", utf8.name: "UTF-8"})
                report = (dst / "inspect/report.md").read_text(encoding="utf-8")
                self.assertIn("CP932（.cpg と DBF の文字コード指定がないため仮定）", report)
                self.assertIn(".cpg=UTF-8", report)
                with ogr.Open(str(dst / "work/prepared.gpkg")) as ds:
                    self.assertEqual(Counter(f.GetField("_value") for f in ds.GetLayer()), {1.5: 255, 2.5: 255})
                utf8.with_suffix(".cpg").write_text("CP932", encoding="ascii")
                error = self.pipeline("numeric", 18, *settings, start=2, fail=True)
                self.assertIn(".cpg", error)
                self.assertIn("Step 1", error)

    def test_explicit_dbf_encoding_overrides_declaration(self):
        path = self.root / "data/河川.shp"
        make_grid(path, (-25000, -95000), 5, field="浸水深", encoding="CP932")
        path.with_suffix(".cpg").write_text("UTF-8", encoding="ascii")
        dst = self.pipeline("numeric", 18, "VALUE_FIELD=浸水深", "SRC_ENCODING=CP932", end=2)
        report = (dst / "inspect/report.md").read_text(encoding="utf-8")
        self.assertIn("CP932（設定で指定）", report)
        with ogr.Open(str(dst / "work/prepared.gpkg")) as ds:
            self.assertEqual(ds.GetLayer().GetFeatureCount(), 255)

    def test_invalid_numeric_field_reports_its_file(self):
        make_grid(self.root / "data/a.shp", (-25000, -95000), 5)
        make_grid(self.root / "data/b.shp", (-24920, -95000), 5, codes=lambda col, row: -9999)
        error = self.pipeline("numeric", 18, "VALUE_KIND=quantity", fail=True)
        self.assertIn("b.shp", error)
        self.assertIn("-9999", error)

    def test_resume_checks_sources_settings_and_outputs(self):
        source = self.root / "data/grid.shp"
        make_grid(source, (-25000, -95000), 5, codes=lambda col, row: 1.50 if col else 0)
        settings = ("VALUE_KIND=quantity", "NUM_FACTOR=0.01")
        dst = self.pipeline("numeric", 18, *settings)
        tj = dst / "tiles/tiles.json"
        original = tj.read_bytes()
        direct = subprocess.run(
            [sys.executable, "tools/make_metadata.py", "--inputs", dst / "inspect/inputs.json",
             "--outdir", dst / "tiles", "--factor", "0.001", "--offset", "0", "--unit", "m",
             "--tile-url", "./{z}/{x}/{y}.png"], check=False, cwd=self.root, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
        self.assertNotEqual(direct.returncode, 0)
        self.assertIn("NUM_FACTOR", direct.stdout)
        self.assertEqual(tj.read_bytes(), original)
        for setting in ("NUM_FACTOR=0.001", "NUM_OFFSET=1", "NUM_UNIT=h", "VALUE_FIELD=other",
                        "MESH_SIZE=10", "UPSCALE=1", "MAX_ZOOM=19"):
            with self.subTest(setting=setting):
                error = self.pipeline("numeric", 18, *settings, setting, start=5, fail=True)
                self.assertIn("Step 1", error)
                self.assertEqual(tj.read_bytes(), original)
        legend = self.root / "colors/water-depth-6rank.json"
        old = legend.read_bytes()
        legend.write_bytes(old + b"\n")
        self.assertIn("凡例", self.pipeline("numeric", 18, *settings, start=4, fail=True))
        legend.write_bytes(old)
        raster = dst / "work/value_hires.tif"
        old = raster.read_bytes()
        raster.write_bytes(b"wrong raster")
        self.assertIn("Step 3", self.pipeline("numeric", 18, *settings, start=5, fail=True))
        raster.write_bytes(old)

        # ファイル名・対象列・件数・ファイルサイズが同じでも DBF の値は変わる。
        with ogr.Open(str(source), 1) as ds:
            layer = ds.GetLayer()
            for feat in layer:
                if feat.GetField("measure"):
                    feat.SetField("measure", 2.5)
                    layer.SetFeature(feat)
        error = self.pipeline("numeric", 18, *settings, "RESUME=true", start=4, fail=True)
        self.assertIn("原典", error)
        self.pipeline("numeric", 18, *settings, "RESUME=true")
        with gdal.Open(str(raster)) as ds:
            self.assertEqual(ds.ReadAsArray().max(), 2.5)
        tiles = read_tiles(dst / "tiles", 18)
        self.assertEqual({tuple(pixel) for tile in tiles.values() for pixel in
                          np.unique(tile.reshape(-1, 4), axis=0) if pixel[3]},
                         {(0, 0, 0, 255), (0, 0, 250, 255)})
        self.assertEqual(json.loads(tj.read_bytes())["datapng"]["numeric"]["factor"], .01)
        self.pipeline("numeric", 18, *settings, end=1)
        self.assertIn("Step 2", self.pipeline("numeric", 18, *settings, start=5, fail=True))

    def test_resume_interrupted_tiling_matches_clean_run(self):
        make_grid(self.root / "data/grid.shp", (-25000, -95000), 5)
        dst = self.pipeline("numeric", 18)
        folder = dst / "tiles"
        expected = {z: read_tiles(folder, z, exact=True) for z in (17, 18)}
        meta = json.loads((folder / "tiles.json").read_bytes())
        kept = next((folder / "18").glob("*/*.png"))
        shutil.copyfile(kept, dst / "kept.png")
        # gdal raster tile が最初の1枚を書いたところで終了する。
        interrupt = f"""gdal() {{
  if [[ "$1" == raster && "$2" == tile ]]; then
    mkdir -p "$TILES_DIR/{kept.parent.relative_to(folder).as_posix()}"
    cp "$OUT_DIR/kept.png" "$TILES_DIR/{kept.relative_to(folder).as_posix()}"
    return 73
  fi
  command gdal "$@"
}}"""
        self.pipeline("numeric", 18, interrupt, start=4, fail=True)
        self.assertEqual(list(folder.glob("*/*/*.png")), [kept])
        os.utime(kept, (1000000000, 1000000000))
        stamp = kept.stat().st_mtime_ns
        self.assertIn("Step 4", self.pipeline("numeric", 18, start=5, fail=True))
        self.assertFalse((folder / "tiles.json").exists())
        self.pipeline("numeric", 18, "RESUME=true", start=4)
        self.assertEqual(kept.stat().st_mtime_ns, stamp)
        for z, tiles in expected.items():
            actual = read_tiles(folder, z, exact=True)
            self.assertEqual(actual.keys(), tiles.keys())
            for key, tile in tiles.items():
                np.testing.assert_array_equal(actual[key], tile)
        self.assertEqual(json.loads((folder / "tiles.json").read_bytes()), meta)
        subprocess.run([sys.executable, "tools/validate_tiles.py", "output/numeric/tiles"],
                       cwd=self.root, check=True)
        # Step 5 の再実行が書き出し前に止まった場合も、前回のファイルを完成品として使わない。
        self.pipeline("numeric", 18, "DATASET_NAME=updated", "run() { return 73; }", start=5, fail=True)
        self.check_incomplete_output(5)
        self.pipeline("numeric", 18, "DATASET_NAME=updated", start=5)
        self.assertEqual(json.loads((folder / "tiles.json").read_bytes())["name"], "updated")
        kept.unlink()
        self.assertIn("Step 4", self.pipeline("numeric", 18, start=5, fail=True))
        self.check_incomplete_output(4)

    def check_incomplete_output(self, step):
        for cmd in (["tools/validate_tiles.py", "output/numeric/tiles"],
                    ["tools/pack_pmtiles.py", "output", "packed"]):
            failed = subprocess.run([sys.executable, *cmd], cwd=self.root, check=False, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
            self.assertNotEqual(failed.returncode, 0, failed.stdout)
            self.assertIn(f"Step {step}", failed.stdout)

    def test_integer_duration_and_null(self):
        make_grid(self.root / "data/grid.shp", (-25000, -95000), 5,
                  codes=lambda col, row: col, as_integer=True)
        dst = self.pipeline("numeric", 18, "VALUE_KIND=quantity", "NUM_UNIT=h", "NUM_FACTOR=1",
                            "RANK_DEF=", "HAZARD_TYPE=洪水", "INDICATOR_NAME=浸水継続時間",
                            "TIME_REFERENCE=浸水開始後", "UNIT_STATUS=documented")
        tj = json.loads((dst / "tiles/tiles.json").read_text(encoding="utf-8"))
        self.assertEqual(tj["indicator"]["name"], "浸水継続時間")
        self.assertEqual(tj["indicator"]["unit"], "h")
        self.assertEqual(tj["datapng"]["numeric"]["unit"], "h")
        self.assertEqual(tj["datapng"]["value_kind"], "depth")  # 既存の読み手向け
        report = (dst / "inspect/report.md").read_text(encoding="utf-8")
        self.assertIn("浸水継続時間", report)
        self.assertNotIn("浸水深", report)
        with gdal.Open(str(dst / "work/value.tif")) as raster:
            values = raster.ReadAsArray()
            self.assertEqual(values[-1, 0], 0)
            self.assertEqual(values[SIDE - 1 - HOLE[1], HOLE[0]], -9999)
        tiles = read_tiles(dst / "tiles", 18)
        self.assertTrue(any(np.any(np.all(img == [0, 0, 0, 255], axis=2)) for img in tiles.values()))

    def test_category_keeps_zero_and_unreached_separate_from_null(self):
        make_grid(self.root / "data/grid.shp", (-25000, -95000), 5,
                  codes=lambda col, row: col % 2, as_integer=True)
        legend = {"id": "states", "nodata_rank": 255, "ranks": [
            {"rank": 0, "title": "対象", "rgb": [100, 0, 0]},
            {"rank": 1, "title": "未到達", "rgb": [0, 100, 0]}]}
        (self.root / "colors/states.json").write_text(json.dumps(legend), encoding="utf-8")
        dst = self.pipeline("palette", 18, "VALUE_KIND=category", "RANK_DEF=colors/states.json",
                            "HAZARD_TYPE=津波", "INDICATOR_NAME=対象区分")
        tj = json.loads((dst / "tiles/tiles.json").read_text(encoding="utf-8"))
        legend = json.loads((dst / "tiles/legend.json").read_text(encoding="utf-8"))
        self.assertEqual(tj["indicator"]["representation"], "category")
        self.assertEqual(tj["indicator"], legend["indicator"])
        self.assertNotIn("mesh_side_m", tj["datapng"])
        with gdal.Open(str(dst / "work/value.tif")) as raster:
            values = raster.ReadAsArray()
            self.assertEqual(values[-1, 0], 0)
            self.assertEqual(values[-1, 1], 1)
            self.assertEqual(values[SIDE - 1 - HOLE[1], HOLE[0]], 255)
        colors = set()
        for img in read_tiles(dst / "tiles", 18).values():
            colors.update(map(tuple, np.unique(img.reshape(-1, 4), axis=0)))
        self.assertEqual(colors, {(0, 0, 0, 0), (100, 0, 0, 255), (0, 100, 0, 255)})

    def test_no_data_does_not_erase_visible_category(self):
        make_grid(self.root / "data/a.shp", (-25000, -95000), 5,
                  codes=lambda col, row: 1 if col < 8 else -1, as_integer=True)
        make_grid(self.root / "data/b.shp", (-25000, -95000), 5,
                  codes=lambda col, row: 2 if col >= 8 else -1, as_integer=True)
        dst = self.pipeline("palette", 18, "VALUE_KIND=category", "RANK_DEF=colors/ksj-hazard-area.json",
                            "HAZARD_TYPE=洪水", "INDICATOR_NAME=区分")
        with gdal.Open(str(dst / "work/value.tif")) as raster:
            values = raster.ReadAsArray()
            self.assertEqual(values[-1, 0], 1)
            self.assertEqual(values[-1, 8], 2)
            self.assertEqual(values[SIDE - 1 - HOLE[1], HOLE[0]], -1)

    def test_conflicting_quantities_and_ranks_stop_before_conversion(self):
        for filename, value in (("a", 1), ("b", 2)):
            make_grid(self.root / f"data/{filename}.shp", (-25000, -95000), 5,
                      codes=lambda col, row, value=value: value if col else 0, as_integer=True)
        for kind, mode in (("quantity", "numeric"), ("quantity", "palette"), ("rank", "palette")):
            with self.subTest(kind=kind, mode=mode):
                error = self.pipeline(mode, 18, f"VALUE_KIND={kind}", fail=True)
                for text in ("値が競合", "a.shp", "b.shp", "FID=", "値=1", "値=2"):
                    self.assertIn(text, error)

    def test_missing_geometry_is_not_a_missing_value(self):
        path = self.root / "data/source.shp"
        make_grid(path, (-25000, -95000), 5, codes=lambda col, row: 1, as_integer=True)
        with ogr.Open(str(path), 1) as ds:
            layer = ds.GetLayer()
            for value in (None, 0, 2, 2):
                feature = ogr.Feature(layer.GetLayerDefn())
                if value is not None:
                    feature.SetField("measure", value)
                layer.CreateFeature(feature)
        for kind, mode, count in (("quantity", "numeric", 3), ("rank", "palette", 2)):
            error = self.pipeline(mode, 18, f"VALUE_KIND={kind}", fail=True)
            for text in ("source.shp", "図形がない", f"計 {count} 件", "FID=258", "FID=259", "NULL 値 2 件"):
                self.assertIn(text, error)
            self.assertEqual("FID=257" in error, kind == "quantity")
            self.assertNotIn("FID=256", error)

    def test_mixed_unsupported_format(self):
        make_grid(self.root / "data/grid.shp", (-25000, -95000), 5)
        make_grid(self.root / "adjacent.shp", (-24920, -95000), 5)
        gdal.VectorTranslate(str(self.root / "data/adjacent.gml"), str(self.root / "adjacent.shp"), format="GML")
        error = self.pipeline("numeric", 18, fail=True)
        self.assertIn("adjacent.gml", error)
        self.assertIn("事前変換", error)
        dst = self.pipeline("numeric", 18, "SRC_PATTERN=grid", end=1)
        self.assertEqual(len(json.loads((dst / "inspect/inputs.json").read_bytes())["files"]), 1)

    def test_conversion_cannot_silently_keep_only_some_features(self):
        make_grid(self.root / "data/source.shp", (-25000, -95000), 5)
        # コマンドが正常終了しても先頭200件しか追加しなかった場合を再現する。
        limit = 'ogr2ogr() { command ogr2ogr -limit 200 "$@"; }'
        error = self.pipeline("numeric", 18, limit, end=2, fail=True)
        self.assertIn("source.shp の有効件数 255 件に対し、変換後は 200 件", error)
        self.assertIn("Step 2", self.pipeline("numeric", 18, start=3, fail=True))

    def test_collapsed_polygon_cannot_pass_by_count_alone(self):
        path = self.root / "data/source.shp"
        make_grid(path, (-25000, -95000), 5, codes=lambda col, row: 1.5)
        with ogr.Open(str(path), 1) as ds:
            layer = ds.GetLayer()
            feature = ogr.Feature(layer.GetLayerDefn())
            feature.SetField("measure", 2.5)
            feature.SetGeometry(ogr.CreateGeometryFromWkt(
                "POLYGON ((-24920 -95000,-24915 -95000,-24910 -95000,-24920 -95000))"))
            layer.CreateFeature(feature)
        error = self.pipeline("numeric", 18, "MESH_SIZE=5", end=2, fail=True)
        self.assertIn("source.shp", error)
        self.assertIn("面積のあるポリゴンが残らない地物が 1 件", error)
        self.assertIn("prepared の FID=", error)

    def test_unsupported_geopackage_column(self):
        src = self.root / "grid.shp"
        make_grid(src, (-25000, -95000), 5)
        gdal.VectorTranslate(str(self.root / "data/input.gpkg"), str(src), format="GPKG",
                             layerCreationOptions=["GEOMETRY_NAME=geom"])
        error = self.pipeline("numeric", 18, fail=True)
        self.assertIn("input.gpkg", error)
        self.assertIn("geometry", error)
        self.assertIn("事前変換", error)

    def test_rank_ignores_transparent_shapes_and_reports_equal_overlap(self):
        for name in ("a", "b"):
            make_grid(self.root / f"data/{name}.shp", (-25000, -95000), 5,
                      codes=lambda col, row: 1 if col else 0, as_integer=True)
        with ogr.Open(str(self.root / "data/b.shp"), 1) as ds:
            layer = ds.GetLayer()
            for code in (None, 0):
                feature = ogr.Feature(layer.GetLayerDefn())
                if code is not None:
                    feature.SetField("measure", code)
                layer.CreateFeature(feature)
        dst = self.pipeline("palette", 18, "VALUE_KIND=rank", end=2)
        data = json.loads((dst / "inspect/inputs.json").read_bytes())
        self.assertEqual(data["equal_overlap_pairs"], 239)
        self.assertIn("239 組", (dst / "inspect/report.md").read_text(encoding="utf-8"))
        with ogr.Open(str(dst / "work/prepared.gpkg")) as ds:
            self.assertEqual(ds.GetLayer().GetFeatureCount(), 478)

    def test_duplicate_categories(self):
        for i in ("a", "b"):
            make_grid(self.root / f"data/{i}.shp", (-25000, -95000), 5,
                      codes=lambda col, row: 1, as_integer=True)
        error = self.pipeline("palette", 18, "VALUE_KIND=category", fail=True)
        self.assertIn("領域が重複", error)

    def test_misaligned_inputs(self):
        make_grid(self.root / "data/a.shp", (-25000, -95000), 5)
        make_grid(self.root / "data/b.shp", (-24919, -95000), 5)
        self.assertIn("原点", self.pipeline("numeric", 18, fail=True))

    def test_mixed_crs(self):
        make_grid(self.root / "data/a.shp", (-25000, -95000), 5)
        make_grid(self.root / "data/b.shp", (-24920, -95000), 5, 2450)
        self.assertIn("CRS が混在", self.pipeline("numeric", 18, fail=True))


if __name__ == "__main__":
    unittest.main()
