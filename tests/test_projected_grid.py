"""Step 1〜5 を合成した投影格子で実行し、元データから XYZ の期待値を直接求める。"""

import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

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


def make_grid(path, origin, step, epsg=2449):
    with ogr.GetDriverByName("ESRI Shapefile").CreateDataSource(str(path)) as ds:
        layer = ds.CreateLayer(path.stem, crs(epsg) if epsg else None, ogr.wkbPolygon)
        layer.CreateField(ogr.FieldDefn("measure", ogr.OFTReal))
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
                feat.SetField("measure", float(CODES[row, col] / 10000))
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
        result = subprocess.run(cmd, cwd=self.root, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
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
