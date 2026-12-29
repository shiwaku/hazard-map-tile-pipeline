"""入力ベクトルデータを検査し、パイプラインの `auto` 値を解決する.

このスクリプトが判定するもの:

  * 値属性 (VALUE_FIELD)   … ランクまたは浸水深が入っている属性
  * 値の種別 (VALUE_KIND)  … rank (離散ランク) か depth (実数値) か
  * 出力タイル種別          … rank -> palette 固定 / depth -> palette も numeric も可
  * メッシュサイズ          … ポリゴン頂点の座標間隔から実測する
  * 最大ズームレベル        … メッシュサイズとデータ中心緯度から算出

判定根拠はすべて report.md に残す. パイプラインの各ステップは inputs.json だけを
読み、判定をやり直さない (根拠とレポートが食い違うと追えなくなるため).

標準ライブラリと osgeo のみを使う.
"""

import argparse
import json
import math
import os
import sys
from collections import Counter

from osgeo import gdal, ogr, osr

gdal.UseExceptions()
ogr.UseExceptions()

VECTOR_EXT = (".shp", ".geojson", ".json", ".gpkg", ".fgb", ".gml")

# 値属性の候補名. 上にあるものほど優先する.
# 国土数値情報は属性名がコード化されているため、実データで確認した対応を持つ.
FIELD_HINTS = [
    # 国土数値情報 洪水浸水想定区域 (河川単位 A31a / 1次メッシュ単位 A31b)
    ("A31a_205", "浸水深ランク（想定最大規模）"),
    ("A31a_105", "浸水深ランク（計画規模）"),
    ("A31a_305", "浸水継続時間ランク"),
    ("A31a_405", "危険区域区分"),
    ("A31b_201", "浸水深ランク（想定最大規模）"),
    ("A31b_101", "浸水深ランク（計画規模）"),
    ("A31b_301", "浸水継続時間ランク"),
    ("A31b_401", "危険区域区分"),
    # 電子化ガイドラインの MAXALL（最大包絡）シェープ. 属性名は日本語で、
    # 浸水深・標高・流速が同居する。DBF が CP932 なので SHAPE_ENCODING が要る
    # （common.sh が設定する）。石川県の公開データで確認。
    ("浸水深", "浸水深（実数値・m）"),
    ("浸水深ﾗﾝｸ", "浸水深ランク"),
    ("浸水深ランク", "浸水深ランク"),
    # 電子化ガイドラインのツールが出力する GIS データで広く見られる名前
    ("GRIDCODE", "ランク"),
    ("gridcode", "ランク"),
    # 汎用
    ("rank", "ランク"),
    ("RANK", "ランク"),
    ("depth", "浸水深"),
    ("DEPTH", "浸水深"),
]

# 除外する属性名 (ID や座標など、値ではないもの).
# MAXALL シェープの先頭属性は MESH（メッシュコード, Integer64）で、
# 値が百万種類あるため「数値型で値が変化する属性」の推定に引っかかる。
# 除外しないとメッシュコードを浸水深として符号化した壊れたタイルが黙って出来る。
FIELD_DENY = {
    "id", "fid", "objectid", "shape_area", "shape_leng", "shape_length",
    "mesh", "meshcode", "mesh_code", "メッシュ", "メッシュコード",
    "標高", "地盤高", "流速",
}

# 細分メッシュ (共通編 表9 / 表10). 1辺の長さ, 緯度差(秒), 経度差(秒)
SUBDIVIDED_MESH = [
    ("5mメッシュ", 5.0, 0.15, 0.225),
    ("10mメッシュ", 10.0, 0.3, 0.45),
    ("12.5mメッシュ", 12.5, 0.375, 0.5625),
    ("25mメッシュ", 25.0, 0.75, 1.125),
    ("50mメッシュ", 50.0, 1.5, 2.25),
    ("100mメッシュ", 100.0, 3.0, 4.5),
]

EARTH_CIRCUMFERENCE = 156543.033928  # ZL0 における赤道上の解像度 (m/px, 256px タイル)


def tile_resolution(zoom, lat_deg):
    return EARTH_CIRCUMFERENCE * math.cos(math.radians(lat_deg)) / (2 ** zoom)


def native_zoom(mesh_m, lat_deg):
    """タイル解像度がメッシュサイズに最も近いズームレベル."""
    return int(round(math.log2(tile_resolution(0, lat_deg) / mesh_m)))


def list_inputs(src_dir, pattern=None):
    out = []
    for root, _dirs, files in os.walk(src_dir):
        for name in sorted(files):
            if not name.lower().endswith(VECTOR_EXT):
                continue
            if pattern and pattern not in name:
                continue
            out.append(os.path.join(root, name))
    return sorted(out)


def _rings(geom):
    """ジオメトリからリング (LinearRing) を平坦に取り出す."""
    name = geom.GetGeometryName()
    if name in ("POLYGON",):
        for i in range(geom.GetGeometryCount()):
            yield geom.GetGeometryRef(i)
    elif name in ("MULTIPOLYGON", "GEOMETRYCOLLECTION"):
        for i in range(geom.GetGeometryCount()):
            yield from _rings(geom.GetGeometryRef(i))
    elif name in ("LINESTRING", "LINEARRING"):
        yield geom


def detect_mesh(layer, max_features=300, *, projected=False):
    """ポリゴン頂点の座標間隔からメッシュサイズを実測する.

    浸水想定区域のポリゴンはメッシュ境界に沿って作られるため、頂点の x 座標 /
    y 座標はメッシュ間隔の格子上に載る. 隣り合う相異なる座標値の差の最頻値が
    メッシュ 1 辺になる.

    元の CRS の (X間隔, Y間隔, サンプル数) を返す。判定できない場合は None。
    """
    xs, ys = set(), set()
    n = 0
    layer.ResetReading()
    for feat in layer:
        geom = feat.GetGeometryRef()
        if geom is None:
            continue
        for ring in _rings(geom):
            for i in range(ring.GetPointCount()):
                x, y = ring.GetPoint_2D(i)
                xs.add(round(x, 9))
                ys.add(round(y, 9))
        n += 1
        if n >= max_features:
            break
    layer.ResetReading()
    # 投影格子は後で全頂点を検査する。先頭が横一列のメッシュでも候補を拾う。
    minimum = 2 if projected else 8
    if len(xs) < minimum or len(ys) < minimum:
        return None

    def mode_diff(values):
        v = sorted(values)
        diffs = Counter()
        for i in range(len(v) - 1):
            d = round(v[i + 1] - v[i], 9)
            if d > 0:
                # 浮動小数の誤差を吸収するため 1e-7 度 (約 1cm) に丸めて数える
                diffs[round(d, 7)] += 1
        if not diffs:
            return None
        return diffs.most_common(1)[0][0]

    dx, dy = mode_diff(xs), mode_diff(ys)
    if dx is None or dy is None:
        return None
    return dx, dy, n


def is_geographic(srs):
    return bool(srs is not None and srs.IsGeographic())


def transform_extent(extent, srs):
    """レイヤ範囲 (minx, maxx, miny, maxy) を EPSG:4326 の (minx, miny, maxx, maxy) にする."""
    minx, maxx, miny, maxy = extent
    tgt = osr.SpatialReference()
    tgt.ImportFromEPSG(4326)
    tgt.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    src = srs.Clone()
    src.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ct = osr.CoordinateTransformation(src, tgt)
    bounds = ct.TransformBounds(minx, miny, maxx, maxy, 101)
    if not all(math.isfinite(v) for v in bounds):
        raise SystemExit("入力範囲を経緯度に変換できない。SRC_SRS を確認すること")
    return bounds


def match_mesh(dx, dy, geographic, tol=0.05):
    """実測した座標間隔を細分メッシュの規定値に突き合わせる.

    地理座標系なら秒で、投影座標系ならメートルで照合する。
    """
    if geographic:
        dx_sec, dy_sec = dx * 3600, dy * 3600
        for name, side_m, lat_sec, lon_sec in SUBDIVIDED_MESH:
            if abs(dx_sec - lon_sec) <= lon_sec * tol and abs(dy_sec - lat_sec) <= lat_sec * tol:
                return {"name": name, "side_m": side_m, "lat_sec": lat_sec, "lon_sec": lon_sec}
        return None

    for name, side_m, lat_sec, lon_sec in SUBDIVIDED_MESH:
        if max(abs(dx - side_m), abs(dy - side_m)) <= 1e-6:
            return {"name": name, "side_m": side_m, "lat_sec": lat_sec, "lon_sec": lon_sec}
    return None


def pick_value_field(field_defs, values_by_field, explicit=None):
    """値属性を選ぶ. 戻り値は (属性名, 選定理由)."""
    names = [f["name"] for f in field_defs]
    if explicit and explicit != "auto":
        if explicit not in names:
            raise SystemExit(f"VALUE_FIELD='{explicit}' が入力に存在しない. 候補: {names}")
        return explicit, "設定で明示指定"

    for hint, label in FIELD_HINTS:
        if hint in names:
            return hint, f"既知の属性名 '{hint}' ({label}) に一致"

    # ヒントに当たらない場合は、数値型で値が変化する属性のうち最初のものを採る.
    for f in field_defs:
        if f["name"].lower() in FIELD_DENY:
            continue
        if f["type"] not in ("Integer", "Integer64", "Real"):
            continue
        vals = values_by_field.get(f["name"], [])
        distinct = {v for v in vals if v is not None}
        if len(distinct) >= 2:
            return f["name"], f"数値型で値が {len(distinct)} 種類ある唯一の候補として推定"

    raise SystemExit(
        "値属性を自動判定できなかった. VALUE_FIELD を設定で明示すること. "
        f"属性一覧: {[(f['name'], f['type']) for f in field_defs]}"
    )


def classify_value_kind(field_type, values, explicit=None):
    """rank か depth かを判定する. 戻り値は (種別, 理由)."""
    vals = [v for v in values if v is not None]
    distinct = sorted({v for v in vals})
    if explicit and explicit != "auto":
        return explicit, "設定で明示指定"

    if not distinct:
        raise SystemExit("値属性がすべて NULL. 入力データを確認すること")

    is_int_type = field_type in ("Integer", "Integer64")
    all_integral = all(float(v).is_integer() for v in distinct)

    # 離散ランクの条件: 整数値のみ、種類が少なく、1 から連番に近い
    if all_integral and len(distinct) <= 32 and min(distinct) >= 0 and max(distinct) <= 32:
        reason = (
            f"整数値 {len(distinct)} 種類 {[int(v) for v in distinct]} "
            f"(型: {field_type}) — 離散ランクと判定"
        )
        return "rank", reason

    if not is_int_type or not all_integral:
        return "depth", (
            f"実数値 {len(distinct)} 種類 (型: {field_type}, "
            f"範囲 {min(distinct):.3f}〜{max(distinct):.3f}) — 実数値と判定"
        )

    return "depth", (
        f"整数型だが値が {len(distinct)} 種類 (範囲 {min(distinct)}〜{max(distinct)}) と多く、"
        "ランクコードの体裁でないため実数値として扱う"
    )


def check_grid(geom, origin, step, path, fid):
    """自動判定したピッチで軸に平行な格子を復元できることを全頂点で検査する。"""
    x0, y0 = origin
    for ring in _rings(geom):
        prev = None
        for x, y, *_ in ring.GetPoints():
            if (abs(math.remainder(x - x0, step)) > 1e-6
                    or abs(math.remainder(y - y0, step)) > 1e-6
                    or (prev and min(abs(x - prev[0]), abs(y - prev[1])) > 1e-6)):
                raise SystemExit(
                    f"投影格子に合わない頂点。{path} FID={fid} ({x}, {y})。"
                    "格子の原点と間隔を確認し、必要に応じて MESH_SIZE を明示すること"
                )
            prev = (x, y)


def inspect_file(path, value_field=None, value_kind=None, sample_limit=200000,
                 *, src_srs="auto", auto_grid=True):
    ds = ogr.Open(path)
    if ds is None:
        raise SystemExit(f"開けない: {path}")
    layer = ds.GetLayer(0)
    defn = layer.GetLayerDefn()

    fields = []
    for i in range(defn.GetFieldCount()):
        fd = defn.GetFieldDefn(i)
        fields.append({"name": fd.GetName(), "type": fd.GetTypeName()})

    if src_srs == "auto":
        srs = layer.GetSpatialRef()
        if srs is None:
            raise SystemExit(f"CRS を判定できない。SRC_SRS を明示すること。{path}")
        srs = srs.Clone()
        if not srs.GetAuthorityCode(None):
            srs.AutoIdentifyEPSG()
    else:
        # Step 2 と同じ CRS でメッシュの単位と経緯度範囲を判定する。
        srs = osr.SpatialReference()
        if srs.SetFromUserInput(src_srs) != 0:
            raise SystemExit(f"SRC_SRS が不正。{src_srs}")
    geographic = is_geographic(srs)
    degrees = geographic and math.isclose(srs.GetAngularUnits(), math.pi / 180)
    metres = srs.IsProjected() and math.isclose(srs.GetLinearUnits(), 1.0)
    if not (degrees or metres):
        raise SystemExit(f"度単位の地理座標系かメートル単位の投影座標系が必要。{path}")
    crs = {
        "authority": srs.GetAuthorityName(None),
        "code": srs.GetAuthorityCode(None),
        "name": srs.GetName(),
        "is_geographic": geographic,
    }
    raw_extent = layer.GetExtent()
    mesh_raw = detect_mesh(layer, projected=not geographic)
    matched = match_mesh(*mesh_raw[:2], geographic) if mesh_raw else None
    verify = auto_grid and not geographic
    if verify and not matched:
        raise SystemExit(f"投影格子の間隔を特定できない。MESH_SIZE を明示すること。{path}")

    values_by_field = {f["name"]: [] for f in fields}
    count = 0
    for feat in layer:
        if verify:
            geom = feat.GetGeometryRef()
            if geom is not None:
                check_grid(geom, (raw_extent[0], raw_extent[2]), matched["side_m"], path, feat.GetFID())
        for f in fields:
            if len(values_by_field[f["name"]]) < sample_limit:
                values_by_field[f["name"]].append(feat.GetField(f["name"]))
        count += 1
    layer.ResetReading()

    picked, pick_reason = pick_value_field(fields, values_by_field, value_field)
    ftype = next(f["type"] for f in fields if f["name"] == picked)
    kind, kind_reason = classify_value_kind(ftype, values_by_field[picked], value_kind)

    vals = [v for v in values_by_field[picked] if v is not None]
    hist = Counter(vals) if kind == "rank" else None

    minx4326, miny4326, maxx4326, maxy4326 = transform_extent(raw_extent, srs)

    mesh = None
    if mesh_raw:
        dx, dy, sampled = mesh_raw
        mesh = {
            "units": "degree" if geographic else "metre",
            "x_step": dx,
            "y_step": dy,
            "sampled_features": sampled,
            "matched": matched,
        }
        if geographic:
            mesh["lon_step_sec"] = round(dx * 3600, 6)
            mesh["lat_step_sec"] = round(dy * 3600, 6)
        # 経緯度格子を選ぶときだけ細分メッシュの規定値（秒）を使う。
        # 規定値に一致しない場合のみ実測値をそのまま使う（地理座標系のときだけ可能）。
        if matched and (geographic or not auto_grid):
            mesh["lon_step_deg"] = matched["lon_sec"] / 3600.0
            mesh["lat_step_deg"] = matched["lat_sec"] / 3600.0
        elif geographic:
            mesh["lon_step_deg"] = dx
            mesh["lat_step_deg"] = dy

    return {
        "path": path,
        "driver": ds.GetDriver().GetName(),
        "layer": layer.GetName(),
        "geometry_type": ogr.GeometryTypeToName(layer.GetGeomType()),
        "feature_count": count,
        "crs": crs,
        "extent": {"minx": minx4326, "maxx": maxx4326, "miny": miny4326, "maxy": maxy4326},
        "extent_native": {"minx": raw_extent[0], "maxx": raw_extent[1],
                          "miny": raw_extent[2], "maxy": raw_extent[3]},
        "fields": fields,
        "value_field": picked,
        "value_field_reason": pick_reason,
        "value_field_type": ftype,
        "value_kind": kind,
        "value_kind_reason": kind_reason,
        "value_min": min(vals) if vals else None,
        "value_max": max(vals) if vals else None,
        "value_distinct": len({v for v in vals}),
        "rank_histogram": {str(int(k)): v for k, v in sorted(hist.items())} if hist else None,
        # 属性値は先頭 sample_limit 件しか読まない（数百万フィーチャの入力があるため）。
        # NULL 件数・値域・種類数はいずれも「読んだ範囲での」値なので、母数は
        # 全フィーチャ数ではなく実際に読んだ件数で数える。全件を母数にすると、
        # 打ち切った分がまるごと NULL として計上される（石川県の MAXALL は
        # 139 万件で、NULL 0 件なのに 119 万件 NULL と報告されていた）。
        "value_sampled": len(values_by_field[picked]),
        "value_truncated": len(values_by_field[picked]) < count,
        "null_count": len(values_by_field[picked]) - len(vals),
        "mesh": mesh,
    }


def mesh_step_label(m):
    """検出した座標間隔を単位付きの文字列にする."""
    if m["units"] == "degree":
        return f"経度 {m['lon_step_sec']}″ × 緯度 {m['lat_step_sec']}″"
    return f"X {m['x_step']:g}m × Y {m['y_step']:g}m"


def build_report(result):
    L = []
    a = L.append
    a(f"# 入力検査レポート: {result['dataset_id']}")
    a("")
    a(f"- 入力ディレクトリ: `{result['src_dir']}`")
    a(f"- ファイル数: {len(result['files'])}")
    a("")
    a("## 判定結果")
    a("")
    a("| 項目 | 値 | 根拠 |")
    a("|------|-----|------|")
    d = result["decisions"]
    a(f"| 値属性 | `{d['value_field']}` | {d['value_field_reason']} |")
    a(f"| 値の種別 | `{d['value_kind']}` | {d['value_kind_reason']} |")
    a(f"| タイル種別 | `{d['tile_type']}` | {d['tile_type_reason']} |")
    a(f"| メッシュ | {d['mesh_label']} | {d['mesh_reason']} |")
    a(f"| 最大ZL | {d['max_zoom']} | {d['max_zoom_reason']} |")
    a(f"| 最小ZL | {d['min_zoom']} | 設定値 |")
    a(f"| 入力 CRS | {d['srs']} | {d['srs_reason']} |")
    grid = "元の投影座標でラスタライズ" if d["grid_bounds"] else "経緯度格子でラスタライズ"
    a(f"| 変換用 CRS | {d['grid_srs']} | {grid} |")
    a("")

    if d["value_kind"] == "depth":
        a("> 元データが実数値なので、**パレットPNG・数値PNG のどちらでも出力できる**。")
        a("> `TILE_TYPE` で選ぶ。既定は `numeric`（指定の係数とオフセットで量子化）。")
        a("")
    else:
        a("> 元データが離散ランクなので、出力は**パレットPNGに限られる**。")
        a("> ランク値から元の実数値は復元できないため、数値PNGにする意味がない。")
        a("")

    a("## 解像度")
    a("")
    a("| ZL | タイル解像度 (m/px) | メッシュ1辺との比 |")
    a("|----|--------------------|------------------|")
    mesh_m = d.get("mesh_side_m")
    for z in range(max(0, d["max_zoom"] - 4), d["max_zoom"] + 2):
        res = tile_resolution(z, d["center_lat"])
        ratio = f"{mesh_m / res:.2f} px/メッシュ" if mesh_m else "—"
        mark = "  ← 採用" if z == d["max_zoom"] else ""
        a(f"| {z} | {res:.3f} | {ratio}{mark} |")
    a("")
    a(f"※ 計算基準緯度: {d['center_lat']:.4f}°（データ範囲の中心）")
    a("")

    a("## ファイル別")
    a("")
    for f in result["files"]:
        a(f"### `{os.path.relpath(f['path'], result['src_dir'])}`")
        a("")
        a(f"- レイヤ: `{f['layer']}` / {f['geometry_type']} / {f['feature_count']} フィーチャ")
        crs = f["crs"]
        a(f"- CRS: {crs['authority']}:{crs['code']} ({crs['name']})")
        e = f["extent"]
        a(f"- 範囲: {e['minx']:.5f}, {e['miny']:.5f} 〜 {e['maxx']:.5f}, {e['maxy']:.5f}")
        a(f"- 属性: {', '.join('%s (%s)' % (x['name'], x['type']) for x in f['fields'])}")
        scope = (f"先頭 {f['value_sampled']:,} 件を読んだ範囲"
                 if f.get("value_truncated") else "全件")
        a(f"- 値属性 `{f['value_field']}` ({f['value_field_type']}): "
          f"{f['value_distinct']} 種類 / NULL {f['null_count']} 件（{scope}）")
        if f["rank_histogram"]:
            a(f"- ランク別件数: {f['rank_histogram']}")
        else:
            a(f"- 値の範囲: {f['value_min']} 〜 {f['value_max']}（{scope}）")
        if f.get("value_truncated"):
            a("  - ※ 値域は読んだ範囲のもの。タイルに書く値域は Step 4 が"
              "ラスター全体から取り直すので、こことは一致しないことがある")
        if f["mesh"]:
            m = f["mesh"]
            matched = m["matched"]["name"] if m["matched"] else "規定の細分メッシュに一致せず"
            a(f"- 座標間隔: {mesh_step_label(m)} → {matched}")
        else:
            a("- 座標間隔: 判定できず（頂点が少ない、または格子状でない）")
        a("")
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="ハザードマップ入力データの検査")
    ap.add_argument("src_dir")
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--pattern", default=None, help="ファイル名に含まれる文字列で絞り込む")
    ap.add_argument("--value-field", default="auto")
    ap.add_argument("--value-kind", default="auto", choices=["auto", "rank", "depth"])
    ap.add_argument("--tile-type", default="auto", choices=["auto", "palette", "numeric"])
    ap.add_argument("--min-zoom", type=int, default=9)
    ap.add_argument("--max-zoom", default="auto")
    ap.add_argument("--max-zoom-margin", type=int, default=3,
                    help="ネイティブZLに加算する段数。既定3はメッシュ1辺が約8pxになる")
    ap.add_argument("--max-zoom-cap", type=int, default=18)
    ap.add_argument("--mesh-size", default="auto", help="'auto' または 1辺のメートル数")
    ap.add_argument("--srs", default="auto")
    ap.add_argument("--raster-grid", choices=["auto", "geographic"], default="auto")
    ap.add_argument("-o", "--outdir", required=True)
    a = ap.parse_args(argv)

    paths = list_inputs(a.src_dir, a.pattern)
    if not paths:
        raise SystemExit(f"入力が見つからない: {a.src_dir} (pattern={a.pattern})")

    files = [inspect_file(p, a.value_field, a.value_kind, src_srs=a.srs,
                          auto_grid=a.raster_grid == "auto" and a.mesh_size == "auto")
             for p in paths]
    if len({(f["crs"]["authority"], f["crs"]["code"]) for f in files}) != 1:
        raise SystemExit("入力の CRS が混在している。座標系ごとにデータセットを分けること")

    kinds = {f["value_kind"] for f in files}
    if len(kinds) > 1:
        raise SystemExit(
            f"値の種別がファイル間で混在している: {kinds}. "
            "ランクと実数値は別のデータセットとして処理すること"
        )
    value_kind = kinds.pop()
    value_field = files[0]["value_field"]
    if len({f["value_field"] for f in files}) > 1:
        raise SystemExit(
            f"値属性がファイル間で異なる: {sorted({f['value_field'] for f in files})}. "
            "VALUE_FIELD を明示するか、データセットを分けること"
        )

    # タイル種別
    if a.tile_type != "auto":
        tile_type, tile_reason = a.tile_type, "設定で明示指定"
        if value_kind == "rank" and tile_type == "numeric":
            raise SystemExit(
                "元データが離散ランクなので数値PNGにはできない "
                "(ランクから元の実数値は復元できない). TILE_TYPE=palette にすること"
            )
    elif value_kind == "rank":
        tile_type, tile_reason = "palette", "元データが離散ランクのため（数値PNGは選べない）"
    else:
        tile_type, tile_reason = "numeric", "元データが実数値のため（パレットPNGも選択可）"

    # CRS
    crs0 = files[0]["crs"]
    if a.srs != "auto":
        srs, srs_reason = a.srs, "設定で明示指定"
    elif crs0["code"]:
        srs = f"{crs0['authority']}:{crs0['code']}"
        srs_reason = f"入力に埋め込まれた CRS ({crs0['name']})"
    else:
        raise SystemExit("CRS を判定できない。SRC_SRS を設定で明示すること")

    # 範囲と中心緯度
    minx = min(f["extent"]["minx"] for f in files)
    maxx = max(f["extent"]["maxx"] for f in files)
    miny = min(f["extent"]["miny"] for f in files)
    maxy = max(f["extent"]["maxy"] for f in files)
    center_lat = (miny + maxy) / 2.0

    # メッシュ
    mesh_side_m, mesh_label, mesh_reason = None, "不明", "判定できず"
    lon_step = lat_step = None
    projected = not crs0["is_geographic"] and a.raster_grid == "auto"
    grid_srs = srs if projected else "EPSG:4326"
    grid_bounds = None
    if a.mesh_size != "auto":
        mesh_side_m = float(a.mesh_size)
        if not math.isfinite(mesh_side_m) or mesh_side_m <= 0:
            raise SystemExit("MESH_SIZE には正の有限値を指定すること")
        mesh_label = f"{mesh_side_m:g}mメッシュ"
        mesh_reason = "設定で明示指定"
        lat_step = mesh_side_m / 5.0 * 0.15 / 3600.0
        lon_step = mesh_side_m / 5.0 * 0.225 / 3600.0
    elif projected:
        sizes = {f["mesh"]["matched"]["side_m"] for f in files}
        if len(sizes) != 1:
            raise SystemExit("投影格子の間隔がファイル間で異なる。入力を分けること")
        mesh_side_m = sizes.pop()
        mesh_label = f"{mesh_side_m:g}mメッシュ"
        mesh_reason = "元の投影座標で頂点間隔を実測し、全頂点とファイル間の格子の整合を確認"
    else:
        meshes = [f["mesh"] for f in files if f["mesh"]]
        matched = [m for m in meshes if m["matched"]]
        if matched:
            m = matched[0]
            mesh_side_m = m["matched"]["side_m"]
            mesh_label = m["matched"]["name"]
            # 3次メッシュ (基準地域メッシュ) は緯度30″×経度45″. その分割数が細分メッシュの分母.
            division = int(round(30.0 / m["matched"]["lat_sec"]))
            mesh_reason = (
                f"頂点座標の間隔を実測（{mesh_step_label(m)}）"
                f" → 細分メッシュ 1/{division}（3次メッシュの{division}分割）"
            )
            lon_step, lat_step = m["lon_step_deg"], m["lat_step_deg"]
        elif meshes and meshes[0].get("lon_step_deg"):
            m = meshes[0]
            lon_step, lat_step = m["lon_step_deg"], m["lat_step_deg"]
            mesh_side_m = lat_step * 3600 / 0.15 * 5.0
            mesh_label = f"約{mesh_side_m:.1f}mメッシュ（規定値に不一致）"
            mesh_reason = (
                f"頂点座標の間隔を実測（{mesh_step_label(m)}）。"
                "細分メッシュの規定値に一致しないため MESH_SIZE の明示を推奨"
            )
        elif meshes:
            m = meshes[0]
            mesh_reason = (
                f"頂点座標の間隔を実測（{mesh_step_label(m)}）が細分メッシュの規定値に一致しない。"
                "投影座標系の入力では格子を決められないため MESH_SIZE を明示すること"
            )

    if projected:
        # -tap は 0 を原点とするため、入力の左下を基準に範囲を固定する。
        lon_step = lat_step = None
        extents = [f["extent_native"] for f in files]
        x0 = min(e["minx"] for e in extents)
        y0 = min(e["miny"] for e in extents)
        if a.mesh_size == "auto":
            for e in extents:
                if (abs(math.remainder(e["minx"] - x0, mesh_side_m)) > 1e-6
                        or abs(math.remainder(e["miny"] - y0, mesh_side_m)) > 1e-6):
                    raise SystemExit("投影格子の原点がファイル間でずれている。入力を分けること")

        def upper(axis, lower):
            distance = max(e[axis] for e in extents) - lower
            return lower + math.ceil((distance - 1e-6) / mesh_side_m) * mesh_side_m

        grid_bounds = [x0, y0, upper("maxx", x0), upper("maxy", y0)]

    # 最大ZL
    if a.max_zoom != "auto":
        max_zoom = int(a.max_zoom)
        max_zoom_reason = "設定で明示指定"
    elif mesh_side_m:
        nz = native_zoom(mesh_side_m, center_lat)
        max_zoom = min(a.max_zoom_cap, nz + a.max_zoom_margin)
        max_zoom_reason = (
            f"ネイティブZL{nz}（タイル解像度がメッシュ {mesh_side_m:g}m に最も近いZL）"
            f"＋{a.max_zoom_margin}段。メッシュ境界を拡大時もくっきり保つため。"
            f"上限{a.max_zoom_cap}でクリップ"
        )
    else:
        raise SystemExit("メッシュサイズを判定できないため最大ZLを決められない。MAX_ZOOM を明示すること")

    if not 0 <= a.min_zoom <= max_zoom <= 30:
        raise SystemExit("0 ≤ MIN_ZOOM ≤ MAX_ZOOM ≤ 30 の範囲で指定すること")

    result = {
        "dataset_id": a.dataset_id,
        "src_dir": a.src_dir,
        "files": files,
        "decisions": {
            "value_field": value_field,
            "value_field_reason": files[0]["value_field_reason"],
            "value_kind": value_kind,
            "value_kind_reason": files[0]["value_kind_reason"],
            "tile_type": tile_type,
            "tile_type_reason": tile_reason,
            "srs": srs,
            "srs_reason": srs_reason,
            "grid_srs": grid_srs,
            "grid_bounds": grid_bounds,
            "mesh_label": mesh_label,
            "mesh_reason": mesh_reason,
            "mesh_side_m": mesh_side_m,
            "lon_step_deg": lon_step,
            "lat_step_deg": lat_step,
            "min_zoom": a.min_zoom,
            "max_zoom": max_zoom,
            "max_zoom_reason": max_zoom_reason,
            "center_lat": center_lat,
            "bounds": [minx, miny, maxx, maxy],
        },
    }

    os.makedirs(a.outdir, exist_ok=True)
    with open(os.path.join(a.outdir, "inputs.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    with open(os.path.join(a.outdir, "report.md"), "w", encoding="utf-8") as f:
        f.write(build_report(result))

    print(build_report(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
