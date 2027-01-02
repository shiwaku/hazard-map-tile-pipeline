"""検証用の原典と拡大前ラスタ・PMTilesを全件照合する。--mlit で犀川だけを調べる。"""

import argparse
import sys
import tempfile
from io import BytesIO
from pathlib import Path

import numpy as np
from osgeo import gdal, ogr, osr
from PIL import Image, features
from pmtiles.reader import MemorySource, Reader, all_tiles

gdal.UseExceptions()
ogr.UseExceptions()

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))

from pack_pmtiles import pack

# 配布ファイルと値属性を変換設定とは独立に指定する。
SAMPLES = {
    "nagoya-tsunami-start": ("nagoya-tsunami-start/*.shp", "浸水時間", 3186996, 17),
    "nagoya-seismic-intensity": ("nagoya-seismic-intensity/*.shp", "I_S", 126385, 14),
    "ksj-bank-ujigawa": ("ksj-flood-ujigawa/A31a-42-25_39_8808040069*.shp", "A31a_405", 5, 18),
}
MLIT_SAMPLE = {"ishikawa-saigawa-mm": ("ishikawa-saigawa/MAXALL.SHP", "浸水深", 1397147, 18)}


# SHP の先頭を1件目とするレコード番号と原値。この組以外の同値重複は許可しない。
KNOWN_DUPLICATES = {"nagoya-tsunami-start": ((740314, 741228, 90),)}


def read_source(pattern, field, count):
    folder, glob = pattern.split("/")
    paths = list((ROOT / "data" / folder).rglob(glob))
    if len(paths) != 1:
        raise ValueError(f"{pattern} の入力が1ファイル必要。取得先を確認してください")
    # 日本語のDBF列名を読む。全件をジオメトリとしてメモリに残さず、代表点だけ保持。
    with gdal.config_option("SHAPE_ENCODING", "CP932"), ogr.Open(str(paths[0])) as src:
        layer = src.GetLayer()
        if layer.GetFeatureCount() != count:
            raise ValueError(f"{pattern} の件数が変わりました。原典の版と検証条件を確認してください")
        crs = layer.GetSpatialRef().Clone()
        col = layer.GetLayerDefn().GetFieldIndex(field)
        if col < 0:
            raise ValueError(f"{field} がありません")
        xy = np.empty((count, 2))
        expected = np.empty(count)
        for i, feature in enumerate(layer):
            geom = feature.GetGeometryRef()
            if field == "A31a_405":
                xy[i] = geom.PointOnSurface().GetPoint_2D()
            else:
                left, right, bottom, top = geom.GetEnvelope()
                xy[i] = (left + right) / 2, (top + bottom) / 2
            expected[i] = feature.GetField(col)
    if not np.all(np.isfinite(expected)):
        raise ValueError("原典に欠損があります。検証条件を確認してください")
    return xy, expected, crs


def transform(xy, src, dst):
    for srs in (src, dst):
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    if src.IsSame(dst):
        return xy
    ct = osr.CoordinateTransformation(src, dst)
    result = np.empty_like(xy)
    for start in range(0, len(xy), 16384):
        block = xy[start:start + 16384]
        result[start:start + len(block)] = np.asarray(ct.TransformPoints(block.tolist()))[:, :2]
    if not np.all(np.isfinite(result)):
        raise ValueError("座標変換に失敗しました")
    return result


def report(label, keys, expected, actual, tolerance, known=()):
    missing = np.isnan(actual)
    changed = (~missing) & (np.abs(expected - actual) > tolerance)
    # 画素内を原値でも並べ、同じ画素の同値・異値の重複分を分けて集計する。
    order = np.lexsort((expected, keys))
    left, right = order[:-1], order[1:]
    repeated = keys[left] == keys[right]
    duplicates = int(repeated.sum())
    same = int((repeated & (expected[left] == expected[right])).sum())
    allowed = sum(keys[i - 1] == keys[j - 1] and expected[i - 1] == expected[j - 1] == value
                  for i, j, value in known)
    unexpected = duplicates - allowed
    print(f"  {label}　同一画素に入った重複分 {duplicates:,} 件（同値 {same:,} 件、"
          f"異値 {duplicates - same:,} 件、既知 {allowed:,} 件、想定外 {unexpected:,} 件）　"
          f"値違い {changed.sum():,} 件　透明化 {missing.sum():,} 件", flush=True)
    if unexpected:
        examples = [(int(i + 1), int(j + 1)) for i, j in zip(left[repeated][:10], right[repeated][:10])]
        print(f"    重複した原典レコード番号の例 {examples}")
    return unexpected == 0 and not (missing | changed).any()


def check_raster(path, xy, crs, expected, tolerance, known=()):
    with gdal.Open(str(path)) as raster:
        coords = transform(xy, crs, raster.GetSpatialRef())
        x0, dx, _, y0, _, dy = raster.GetGeoTransform()
        col = np.floor((coords[:, 0] - x0) / dx).astype(np.int64)
        row = np.floor((coords[:, 1] - y0) / dy).astype(np.int64)
        w, h = raster.RasterXSize, raster.RasterYSize
        inside = (col >= 0) & (col < w) & (row >= 0) & (row < h)
        band = raster.GetRasterBand(1)
        actual = np.full(len(xy), np.nan)
        actual[inside] = band.ReadAsArray()[row[inside], col[inside]]
        actual[actual == band.GetNoDataValue()] = np.nan
    return report("拡大前", row * w + col, expected, actual, tolerance, known)


def check_tiles(path, xy, crs, expected, tolerance, zoom, unit="", known=()):
    read = MemorySource(path.read_bytes())
    meta = Reader(read).metadata()
    if meta["maxzoom"] != zoom:
        raise ValueError(f"{path} の最大ズームを確認してください")
    if tolerance:
        spec = meta["datapng"]["numeric"]
        if (spec["factor"], spec["offset"], spec["unit"]) != (.001, 0, unit):
            raise ValueError("検証対象の数値設定が変わっています")
    else:
        codes = {int(item["value"], 16): item["rank"] for item in meta["legend"]["items"]}

    geo = osr.SpatialReference()
    geo.ImportFromEPSG(4326)
    coords = transform(xy, crs, geo)
    world = 256 * (1 << zoom)
    x = np.floor((coords[:, 0] + 180) / 360 * world).astype(np.int64)
    latitude = np.deg2rad(coords[:, 1])
    y = np.floor((1 - np.arcsinh(np.tan(latitude)) / np.pi) / 2 * world).astype(np.int64)
    # 同じタイルに入る点をまとめ、各画像を1度だけ復号する。
    ids = (y // 256 << zoom) + x // 256
    order = np.argsort(ids)
    keys, start = np.unique(ids[order], return_index=True)
    groups = {key: order[i:j] for key, i, j in zip(keys, start, [*start[1:], len(order)])}
    actual = np.full(len(expected), np.nan)
    for (z, tx, ty), tile in all_tiles(read):
        indices = groups.get((ty << zoom) + tx) if z == zoom else None
        if indices is None:
            continue
        if tile[12:16] != b"VP8L":
            raise ValueError("可逆WebPではありません")
        with Image.open(BytesIO(tile)) as image:
            rgba = np.asarray(image.convert("RGBA"))[y[indices] % 256, x[indices] % 256]
        r, g, b, alpha = rgba.astype(np.int32).T
        rgb = (r << 16) + (g << 8) + b
        if tolerance:
            # この検証の震度・浸水深は全件が正の値。
            actual[indices[alpha == 255]] = rgb[alpha == 255] * spec["factor"]
        else:
            # 凡例外の不透明色は値違い。透明画素やタイル欠落とは分けて数える。
            actual[indices[alpha != 0]] = np.inf
            for color, code in codes.items():
                actual[indices[(alpha == 255) & (rgb == color)]] = code
    return report(f"ZL{zoom}", y * world + x, expected, actual, tolerance, known)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", type=Path, help="照合する既存PMTilesのフォルダ")
    parser.add_argument("--output", type=Path, default=ROOT / "output")
    parser.add_argument("--mlit", action="store_true", help="犀川 MAXALL の1mm刻みのレイヤーを照合")
    args = parser.parse_args()
    if not features.check("webp"):
        raise SystemExit("可逆WebPを読めるPillowが必要です。READMEの実行環境を確認してください")
    ok = True
    samples = MLIT_SAMPLE if args.mlit else SAMPLES
    for name, (pattern, field, count, zoom) in samples.items():
        print(f"{name}　{field}　{count:,} 件", flush=True)
        xy, expected, crs = read_source(pattern, field, count)
        tolerance = .0005 if field in ("I_S", "浸水深") else 0
        known = KNOWN_DUPLICATES.get(name, ())
        ok &= check_raster(args.output / name / "work/value.tif", xy, crs, expected, tolerance, known)
        if args.mlit and args.site is None:
            # 公開用のサイトを触らず、今回検証する1レイヤーだけをまとめる。
            with tempfile.TemporaryDirectory() as tmp:
                target = Path(tmp) / f"{name}.pmtiles"
                pack(args.output / name / "tiles", target)
                ok &= check_tiles(target, xy, crs, expected, tolerance, zoom, unit="m")
        else:
            site = args.site or ROOT / "_site"
            ok &= check_tiles(site / f"{name}.pmtiles", xy, crs, expected, tolerance, zoom,
                              unit="m" if args.mlit else "", known=known)
    if not ok:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
