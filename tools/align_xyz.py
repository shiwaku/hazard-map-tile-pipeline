"""元の投影格子の RGBA を最大ズームの XYZ 画素に合わせる。"""

import argparse
import math

from osgeo import gdal, osr

gdal.UseExceptions()
osr.UseExceptions()

HALF_WORLD = math.pi * 6378137
TILE_SIZE = 256


def xyz_window(dataset, zoom):
    """投影格子の外周をカバーする WebMercatorQuad タイルの外縁と画素数。"""
    x, dx, rx, y, ry, dy = dataset.GetGeoTransform()
    if rx or ry or dx <= 0 or dy >= 0:
        raise ValueError("北が上の格子が必要")
    source = dataset.GetSpatialRef()
    if source is None or not source.IsProjected():
        raise ValueError("入力の投影座標系が無い。Step 1 から実行すること")
    target = osr.SpatialReference()
    target.ImportFromEPSG(3857)
    source.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    target.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ct = osr.CoordinateTransformation(source, target)
    # 辺が投影後に曲がるため、四隅のほか辺上もサンプリングする。
    west, south, east, north = ct.TransformBounds(
        x, y + dataset.RasterYSize * dy, x + dataset.RasterXSize * dx, y, 101
    )
    if not (-HALF_WORLD <= west < east <= HALF_WORLD and -HALF_WORLD <= south < north <= HALF_WORLD):
        raise ValueError("入力範囲が WebMercatorQuad の外にある。SRC_SRS を確認すること")

    span = 2 * HALF_WORLD / 2**zoom
    left = math.floor((west + HALF_WORLD) / span)
    top = math.floor((HALF_WORLD - north) / span)
    right = math.ceil((east + HALF_WORLD) / span)
    bottom = math.ceil((HALF_WORLD - south) / span)
    bounds = (span * left - HALF_WORLD, HALF_WORLD - span * bottom,
              span * right - HALF_WORLD, HALF_WORLD - span * top)
    width, height = TILE_SIZE * (right - left), TILE_SIZE * (bottom - top)
    if min(width, height) < 1 or max(width, height) > 2**31 - 1:
        raise ValueError("最大ズームでの VRT の大きさが不正")
    return bounds, width, height


def align_rgba(src, dst, zoom):
    with gdal.Open(src) as dataset:
        bounds, width, height = xyz_window(dataset, zoom)
        # gdalwarp -et 0 -r near -srcalpha -dstalpha に相当する。
        # 座標変換の近似を許すと格子線のすぐそばで別の画素を参照することがある。
        with gdal.Warp(dst, dataset, format="VRT", dstSRS="EPSG:3857",
                       outputBounds=bounds, width=width, height=height,
                       resampleAlg="near", errorThreshold=0.0,
                       srcAlpha=True, dstAlpha=True) as vrt:
            if vrt.RasterCount != 4:
                raise ValueError("RGBA の4バンドを生成できない")
        print(f"WebMercatorQuad ZL{zoom}, {width} × {height} px, -et 0, {bounds}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("output")
    parser.add_argument("--zoom", type=int, required=True)
    args = parser.parse_args()
    align_rgba(args.source, args.output, args.zoom)
