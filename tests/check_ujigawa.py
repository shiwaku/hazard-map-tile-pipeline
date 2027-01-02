"""宇治川の2層を原典の全セル中心と最大ズームの全画素で照合する。"""

import argparse
import json
from collections import defaultdict
from io import BytesIO
from itertools import pairwise
from pathlib import Path

import numpy as np
from check_hazard_samples import ROOT, check_raster, check_tiles
from osgeo import ogr
from PIL import Image
from pmtiles.reader import MemorySource, Reader, all_tiles

# 原典の種類、属性、地物数、格子幅、最大ズーム、凡例を生成結果とは別に指定する。
LAYERS = {
    "ksj-flood-ujigawa": (20, "A31a_205", 1547, 5, 18, "water-depth-6rank"),
    "ksj-duration-ujigawa": (30, "A31a_305", 1125, 10, 17, "flood-duration-7rank"),
}


def polygon_cells(geom, scale):
    """格子の各行を横切る縦辺を対にする。外周だけを埋めると内側の穴を見落とす。"""
    if geom is None or geom.IsEmpty():
        raise ValueError("原典に面のない地物があります")
    if geom.GetGeometryName() == "MULTIPOLYGON":
        for part in geom:
            yield from polygon_cells(part, scale)
        return
    if geom.GetGeometryName() != "POLYGON":
        raise ValueError(f"原典の図形がポリゴンではありません。{geom.GetGeometryName()}")
    edges = defaultdict(list)
    for ring in geom:
        xy = np.asarray(ring.GetPoints())[:, :2]
        vertices = np.rint(xy * scale).astype(np.int64)
        # 原典の座標は小数8桁に丸められている。
        if np.any(np.abs(xy - vertices / scale) > 5.1e-9):
            raise ValueError("頂点が原典の格子線から外れています")
        for (x1, y1), (x2, y2) in pairwise(vertices):
            if y1 == y2:
                continue
            if x1 != x2:
                raise ValueError("原典に格子線に沿わない辺があります")
            for y in range(min(y1, y2), max(y1, y2)):
                edges[y].append(x1)
    for y, xs in edges.items():
        xs.sort()
        for west, east in zip(xs[::2], xs[1::2], strict=True):
            for x in range(west, east):
                yield x, y


def source_cells(kind, field, count, scale, ranks):
    paths = list((ROOT / "data/ksj-flood-ujigawa").rglob(f"A31a-{kind}-25_39_8808040069*.shp"))
    if len(paths) != 1:
        raise ValueError(f"宇治川の A31a-{kind} が1ファイル必要です")
    cells = {}
    with ogr.Open(str(paths[0])) as ds:
        layer = ds.GetLayer()
        crs = layer.GetSpatialRef().Clone()
        if layer.GetFeatureCount() != count or crs.GetAuthorityCode(None) != "6668":
            raise ValueError(f"{paths[0].name} の地物数または座標系が変わりました")
        for feature in layer:
            code = feature[field]
            before = len(cells)
            if code not in ranks:
                raise ValueError(f"{field} の未定義コード {code}")
            for cell in polygon_cells(feature.GetGeometryRef(), scale):
                if cell in cells:
                    raise ValueError(f"{field} で原典のセル {cell} が重複しています")
                cells[cell] = code
            if len(cells) == before:
                raise ValueError(f"{field} FID={feature.GetFID()} にセルがありません")
    return cells, crs


def expected_tile(grid, origin, scale, zoom, x, y):
    """XYZの画素中心を経緯度に戻し、原典から復元したセルのコードを求める。"""
    world = 256 * (1 << zoom)
    centre = np.arange(256) + .5
    lon = (256 * x + centre) * 360 / world - 180
    lat = np.rad2deg(np.arctan(np.sinh(np.pi * (1 - 2 * (256 * y + centre) / world))))
    col = np.floor(lon * scale[0]).astype(int) - origin[0]
    row = np.floor(lat * scale[1]).astype(int) - origin[1]
    h, w = grid.shape
    expected = grid[np.ix_(row.clip(0, h - 1), col.clip(0, w - 1))]
    expected[:, (col < 0) | (col >= w)] = 0
    expected[(row < 0) | (row >= h)] = 0
    return expected


def differences(expected, rgba, colors):
    valid = expected != 0
    alpha = rgba[:, :, 3]
    missing = valid & (alpha != 255)
    extra = (~valid) & (alpha != 0)
    changed = valid & (alpha == 255) & np.any(rgba[:, :, :3] != colors[expected], axis=2)
    return np.array([missing.sum(), extra.sum(), changed.sum()])


def check_pixels(path, cells, scale, zoom, ranks):
    coords = np.array(list(cells))
    origin = coords.min(axis=0)
    end = coords.max(axis=0) + 1
    width, height = end - origin
    grid = np.zeros((height, width), dtype=np.uint8)
    cols, rows = (coords - origin).T
    grid[rows, cols] = list(cells.values())
    colors = np.zeros((max(ranks) + 1, 3), dtype=np.uint8)
    for code, color in ranks.items():
        colors[code] = color
    read = MemorySource(path.read_bytes())
    legend = Reader(read).metadata()["legend"]
    if {i["rank"]: [i["r"], i["g"], i["b"]] for i in legend["items"]} != ranks:
        raise ValueError(f"{path.name} の凡例と原典用の配色が一致しません")
    tiles = {(x, y): data for (z, x, y), data in all_tiles(read) if z == zoom}
    # 収録済み座標だけを走査すると、タイルごと抜けた箇所を検出できない。
    (west, south), (east, north) = np.array([origin, end]) / scale
    x0, x1 = np.floor((np.array([west, east]) + 180) / 360 * 2**zoom).astype(int)
    lat = np.radians([north, south])
    y0, y1 = np.floor((1 - np.arcsinh(np.tan(lat)) / np.pi) / 2 * 2**zoom).astype(int)
    errors = np.zeros(3, dtype=np.int64)
    total = valid = 0
    for x in range(x0, x1 + 1):
        for y in range(y0, y1 + 1):
            expected = expected_tile(grid, origin, scale, zoom, x, y)
            total += expected.size
            valid += np.count_nonzero(expected)
            data = tiles.pop((x, y), None)
            if data is None:
                errors[0] += np.count_nonzero(expected)
                continue
            with Image.open(BytesIO(data)) as image:
                if image.size != (256, 256):
                    raise ValueError(f"{zoom}/{x}/{y} が256×256画素ではありません")
                errors += differences(expected, np.asarray(image.convert("RGBA")), colors)
    print(f"  ZL{zoom} 全 {total:,} 画素（原典の有効範囲 {valid:,} 画素）　"
          f"欠落 {errors[0]:,}　余分 {errors[1]:,}　色違い {errors[2]:,}　範囲外タイル {len(tiles)}")
    return not (tiles or errors.any())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=ROOT / "output")
    parser.add_argument("--site", type=Path, default=ROOT / "_site")
    args = parser.parse_args()
    ok = True
    for name, (kind, field, count, step, zoom, legend) in LAYERS.items():
        # 3次メッシュの経度45秒・緯度30秒を等分した格子。1度あたりのセル数。
        scale = np.array([80000 // step, 120000 // step])
        definition = json.loads((ROOT / f"colors/{legend}.json").read_bytes())
        ranks = {item["rank"]: item["rgb"] for item in definition["ranks"]}
        cells, crs = source_cells(kind, field, count, scale, ranks)
        print(f"{name}　{field}　{count:,} 地物　{len(cells):,} セル")
        centres = (np.array(list(cells)) + .5) / scale
        codes = np.array(list(cells.values()))
        archive = args.site / f"{name}.pmtiles"
        ok &= check_raster(args.output / name / "work/value.tif", centres, crs, codes, 0)
        ok &= check_tiles(archive, centres, crs, codes, 0, zoom)
        ok &= check_pixels(archive, cells, scale, zoom, ranks)
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
