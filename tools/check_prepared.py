"""GeoPackage に今回追加した件数と、ラスタライズに使える面が残っているかを確認する。"""

import argparse
import math

from osgeo import ogr

ogr.UseExceptions()


def verify(path, source, before, expected):
    with ogr.Open(path) as ds:
        layer = ds.GetLayerByName("prepared")
        added = layer.GetFeatureCount() - before
        if added != expected:
            raise SystemExit(f"{source} の有効件数 {expected} 件に対し、変換後は {added} 件")
        # FID が 1 始まりで連続という仮定は置かない。追記前の件数だけ読み飛ばす。
        layer.SetNextByIndex(before)
        lost, examples = 0, []
        for _ in range(added):
            feature = layer.GetNextFeature()
            if feature is None:
                raise SystemExit(f"{source} の変換結果を最後まで読み取れません")
            geom = feature.GetGeometryRef()
            # -makevalid が退化した面を線に変えると、行数が変わらなくても値が消える。
            if geom is not None and geom.GetGeometryName() in ("POLYGON", "MULTIPOLYGON"):
                area = geom.GetArea()
                if math.isfinite(area) and area > 0:
                    continue
            lost += 1
            if len(examples) < 10:
                examples.append(f"FID={feature.GetFID()}")
        if lost:
            raise SystemExit(f"{source} の変換後に面積のあるポリゴンが残らない地物が {lost} 件あります。"
                             f"prepared の {', '.join(examples)}。原典の形状を確認してください")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path")
    parser.add_argument("source")
    parser.add_argument("before", type=int)
    parser.add_argument("expected", type=int)
    args = parser.parse_args()
    verify(args.path, args.source, args.before, args.expected)
