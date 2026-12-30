"""区分ポリゴンごとに、内側の画素中心にそのコードが残っているか調べる。"""

import argparse
import math

from osgeo import gdal, ogr

gdal.UseExceptions()
ogr.UseExceptions()


def represented(geom, code, raster):
    """辺上だけの画素では合格としない。大きいポリゴンも1行ずつ確認する。"""
    x0, dx, _, y0, _, dy = raster.GetGeoTransform()
    west, east, south, north = geom.GetEnvelope()
    left = max(0, math.floor((west - x0) / dx))
    right = min(raster.RasterXSize, math.ceil((east - x0) / dx))
    top = max(0, math.floor((north - y0) / dy))
    bottom = min(raster.RasterYSize, math.ceil((south - y0) / dy))
    if left >= right:
        return False
    point = ogr.Geometry(ogr.wkbPoint)
    band = raster.GetRasterBand(1)
    for row in range(top, bottom):
        values = band.ReadAsArray(left, row, right - left, 1)[0]
        for col in (values == code).nonzero()[0]:
            point.SetPoint_2D(0, x0 + (left + col + .5) * dx, y0 + (row + .5) * dy)
            if geom.Contains(point):
                return True
    return False


def verify(path, raster_path, nodata):
    count = lost = 0
    examples = []
    with ogr.Open(path) as ds, gdal.Open(raster_path) as raster:
        for feature in ds.GetLayerByName("prepared"):
            code = feature.GetField("_value")
            if code is None or code == nodata:
                continue
            count += 1
            geom = feature.GetGeometryRef()
            if geom is None or not represented(geom, code, raster):
                lost += 1
                if len(examples) < 10:
                    examples.append(feature.GetFID())
    if not count or lost:
        raise SystemExit(f"区分ポリゴン {count} 件中 {lost} 件の内部に対応する画素がありません。"
                         f"prepared の FID 例 {examples}。格子間隔や区域の表現方法を見直してください")
    print(f"区分ポリゴン全 {count} 件で、内部の少なくとも1画素に元コードを確認しました")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("features")
    parser.add_argument("raster")
    parser.add_argument("nodata", type=int)
    args = parser.parse_args()
    verify(args.features, args.raster, args.nodata)
