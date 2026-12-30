"""Step 1〜5 を合成した投影格子で実行し、元データから XYZ の期待値を直接求める。"""

import json
import math
import shutil
import subprocess
import tempfile
import unittest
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


def make_grid(path, origin, step, epsg=2449, *, codes=None, as_integer=False):
    with ogr.GetDriverByName("ESRI Shapefile").CreateDataSource(str(path)) as ds:
        layer = ds.CreateLayer(path.stem, crs(epsg) if epsg else None, ogr.wkbPolygon)
        layer.CreateField(ogr.FieldDefn("measure", ogr.OFTInteger if as_integer else ogr.OFTReal))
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
                feat.SetField("measure", int(value) if as_integer else float(value))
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


def read_tiles(folder, zoom):
    tiles = {}
    for path in (folder / str(zoom)).glob("*/*.png"):
        with Image.open(path) as image:
            tile = np.array(image.convert("RGBA"))
        # 完全透明な画素では RGB は不問。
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

    def pipeline(self, kind, zoom, *settings, fail=False):
        conf = self.root / "grid.conf"
        conf.write_text("\n".join([
            f"DATASET_ID={kind}", "SRC_DIR=data", "VALUE_FIELD=measure", "VALUE_KIND=depth",
            f"TILE_TYPE={kind}", "RANK_DEF=colors/water-depth-6rank.json",
            f"NUM_FACTOR={FACTOR}", f"MIN_ZOOM={zoom - 1}", "PROCESSES=1", *settings, "",
        ]), encoding="utf-8")
        cmd = [shutil.which("bash") or "bash", "scripts/run_pipeline.sh", "grid.conf"]
        if fail:
            cmd.extend(["--to", "1"])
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
