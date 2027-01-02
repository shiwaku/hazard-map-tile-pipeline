"""入力ベクトルデータを検査し、パイプラインの `auto` 値を解決する.

このスクリプトが判定するもの:

  * 値属性 (VALUE_FIELD)   … コードまたは量を格納した属性
  * 値の種別 (VALUE_KIND)  … 区分コード (rank / category) または量 (depth / quantity)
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
import re
import sqlite3
import sys
import tempfile
from collections import Counter
from itertools import pairwise
from statistics import median

import mlit_input
import rankdef
from design_rainfall import SOURCE as RAINFALL_SOURCE
from design_rainfall import check_forcing, check_scenarios
from osgeo import gdal, ogr, osr
from value_checks import ValueAudit, indicator_metadata

gdal.UseExceptions()
ogr.UseExceptions()

VECTOR_EXT = (".shp", ".geojson", ".json", ".gpkg", ".fgb", ".gml")

# 既知の属性名。複数の指標がある場合、リストの順番では決めない。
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
    "標高", "地盤高", "流速", "i_no", "j_no", "x座標", "y座標",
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
    return round(math.log2(tile_resolution(0, lat_deg) / mesh_m))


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


def dbf_encoding(path, requested):
    """SHP ごとに GDAL が読んだ宣言を優先し、指定のない日本語 DBF にだけ CP932 を仮定する。"""
    if not str(path).lower().endswith(".shp"):
        return "", ""
    if requested and requested != "auto":
        return requested, "設定で指定"
    with gdal.OpenEx(str(path), gdal.OF_VECTOR) as ds:
        info = ds.GetLayer(0).GetMetadata("SHAPEFILE")
    declared = info.get("SOURCE_ENCODING")
    if "CPG_VALUE" in info:
        reason = f".cpg={info['CPG_VALUE']}"
    elif "LDID_VALUE" in info:
        reason = f"LDID={info['LDID_VALUE']}"
    elif not declared:
        return "CP932", ".cpg と DBF の文字コード指定がないため仮定"
    else:
        reason = "GDAL の設定"
    if not declared:
        raise ValueError(f"{reason} を解釈できません。SRC_ENCODING を指定してください")
    return declared, reason


def open_vector(path, encoding):
    options = [f"ENCODING={encoding}"] if encoding else []
    return gdal.OpenEx(str(path), gdal.OF_VECTOR, open_options=options)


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


def pick_value_field(field_defs, explicit=None):
    """値属性を選ぶ. 戻り値は (属性名, 選定理由)."""
    names = [f["name"] for f in field_defs]
    if explicit and explicit != "auto":
        if explicit not in names:
            raise SystemExit(f"VALUE_FIELD='{explicit}' が入力に存在しない. 候補: {names}")
        return explicit, "設定で明示指定"

    # 座標・識別子を除き、候補が複数ある場合は先頭の列を採用しない。
    candidates = []
    for f in field_defs:
        key = f["name"].lower()
        if key in FIELD_DENY or re.fullmatch(
                r"(?:経度|緯度|[xy]|lon|lng|lat|latitude|longitude)(?:_?\d+|_?coord|_?deg|[（(].*[）)])?", key):
            continue
        if f["type"] not in ("Integer", "Integer64", "Real"):
            continue
        candidates.append(f["name"])
    # MAXALL の浸水深とそのランクが併記されている場合は従来どおり原値を使う。
    if "浸水深" in candidates and set(candidates) <= {
            "浸水深", "浸水深ﾗﾝｸ", "浸水深ランク", "流速ﾗﾝｸ", "流速ランク"}:
        return "浸水深", "浸水深の原値を優先（MAXALL 形式）"
    if len(candidates) == 1:
        name = candidates[0]
        for hint, label in FIELD_HINTS:
            if name == hint:
                return name, f"既知の属性名 '{name}' ({label}) に一致"
        return name, "座標と識別子を除いた数値属性の候補が1列"
    if candidates:
        raise SystemExit(f"数値属性が複数あります。VALUE_FIELD を明示してください。候補: {candidates}")

    raise SystemExit(
        "値属性を自動判定できなかった. VALUE_FIELD を設定で明示すること. "
        f"属性一覧: {[(f['name'], f['type']) for f in field_defs]}"
    )


def classify_value_kind(field_type, values, explicit=None):
    """rank か depth かを判定する. 戻り値は (種別, 理由)."""
    vals = [v for v in values if v is not None]
    distinct = sorted({v for v in vals})
    if explicit and explicit != "auto":
        # 既存の変換処理・TileJSONでは depth が時間などの数値も含む。
        kind = {"quantity": "depth", "category": "rank"}.get(explicit, explicit)
        return kind, f"設定で明示指定（{explicit}）"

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


class PolygonIndex:
    """ファイル間も含めた内部の重なりを調べる。SQLite の一時ファイルに図形を退避する。"""

    def __init__(self):
        self.db = sqlite3.connect("")
        self.db.execute("CREATE VIRTUAL TABLE bounds USING rtree(id, xmin, xmax, ymin, ymax)")
        self.db.execute("CREATE TABLE shapes (id INTEGER PRIMARY KEY, source, fid, value, "
                        "west, east, south, north, geom)")
        self.paths = {}
        self.equal_pairs = 0

    def add(self, geom, path, fid, value):
        source = self.paths.setdefault(path, len(self.paths))
        west, east, south, north = geom.GetEnvelope()
        # RTree は単精度で外側に丸める。辺を共有する格子を倍精度の境界で除外してから
        # 図形の内部を比較する。外接矩形が重なるだけでは競合にしない。
        bounds = (east, west, north, south)
        candidates = self.db.execute(
            "SELECT source, fid, value, geom FROM bounds JOIN shapes USING (id) "
            "WHERE xmin < ? AND xmax > ? AND ymin < ? AND ymax > ? "
            "AND west < ? AND east > ? AND south < ? AND north > ?", bounds * 2)
        for other_source, other_fid, other_value, raw in candidates:
            other = ogr.CreateGeometryFromWkb(raw)
            # 閉じていない四隅を持つ旧版のメッシュでは、照合用のコピーだけを閉じる。
            current = geom.Clone()
            current.CloseRings()
            other.CloseRings()
            if not current.Intersects(other) or current.Touches(other):
                continue
            if value is not None and value == other_value:
                self.equal_pairs += 1
                continue
            other_path = next(p for p, i in self.paths.items() if i == other_source)
            here = f"{path} FID={fid}"
            there = f"{other_path} FID={other_fid}"
            if value is None:  # category は同じコードでも区域の内部を重ねない。
                raise ValueError(f"区分の領域が重複しています。レイヤーを分けてください。{here} / {there}")
            raise ValueError(f"重なる地物の値が競合しています。{here} 値={value} / {there} 値={other_value}。"
                             "原典の採用条件を確認して重なりを解消するか、レイヤーを分けてください")
        index = self.db.execute("INSERT INTO shapes VALUES(NULL,?,?,?,?,?,?,?,?)",
                                (source, fid, value, west, east, south, north, bytes(geom.ExportToWkb()))).lastrowid
        self.db.execute("INSERT INTO bounds VALUES(?,?,?,?,?)", (index, west, east, south, north))

    def close(self):
        self.db.close()


class CategoryIndex(PolygonIndex):
    def add(self, geom, path, fid, value=None):
        if geom is None or geom.IsEmpty() or not geom.IsValid():
            raise ValueError(f"区分ポリゴンが空または無効です。入力を修正してください。{path} FID={fid}")
        super().add(geom, path, fid, None)


def check_overlaps(files, representation, nodata):
    """値の種別と全入力の CRS を確定してから、原値を使って競合を判定する。"""
    index = CategoryIndex() if representation == "category" else PolygonIndex()
    try:
        for info in files:
            path = info["path"]
            with open_vector(path, info["src_encoding"]) as ds:
                layer = ds.GetLayer(0)
                col = layer.GetLayerDefn().GetFieldIndex(info["value_field"])
                for feature in layer:
                    value = feature.GetField(col)
                    if value is None or value == nodata:
                        continue
                    geom = feature.GetGeometryRef()
                    if geom is None or geom.IsEmpty():
                        raise ValueError(f"{path} FID={feature.GetFID()} の図形が空です")
                    if geom.GetGeometryName() not in ("POLYGON", "MULTIPOLYGON"):
                        raise ValueError(f"{path} FID={feature.GetFID()} は {geom.GetGeometryName()} です。"
                                         "対象レイヤーをポリゴンに事前変換してください")
                    index.add(geom, path, feature.GetFID(), value)
        return index.equal_pairs
    finally:
        index.close()


def inspect_file(path, value_field=None, value_kind=None, sample_limit=200000,
                 *, src_srs="auto", auto_grid=True, tile_type="auto", legend=None,
                 factor=0.01, offset=0.0, division=None, src_encoding="auto"):
    encoding, encoding_reason = dbf_encoding(path, src_encoding)
    ds = open_vector(path, encoding)
    layer = ds.GetLayer(0)
    if ds.GetDriver().ShortName == "GPKG" and layer.GetGeometryColumn().lower() != "geometry":
        raise ValueError(f"{path} の形状列は {layer.GetGeometryColumn()!r} です。"
                         "形状列が geometry の GeoPackage か GeoJSON に事前変換してください")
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
            # AutoIdentifyEPSG の対象外でも WKT 自体が有効なことがある。
            with osr.ExceptionMgr(useExceptions=False):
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
        "wkt": srs.ExportToWkt() if not srs.GetAuthorityCode(None) else None,
    }
    raw_extent = layer.GetExtent()
    if division:
        # 検査済みの地域メッシュは一つだけでも格子幅が確定する。
        side = 1000 / division
        mesh_raw = (1 / (80 * division), 1 / (120 * division), layer.GetFeatureCount())
        matched = {"name": f"約{side:g}mメッシュ", "side_m": side,
                   "lat_sec": 30 / division, "lon_sec": 45 / division}
    else:
        mesh_raw = detect_mesh(layer, projected=not geographic)
        matched = match_mesh(*mesh_raw[:2], geographic) if mesh_raw else None
    verify = auto_grid and not geographic

    # 先頭に NULL しかない列も候補に残す。格子の推定と値の検査は別に行う。
    edges = []
    if geographic and mesh_raw and not matched and auto_grid:
        for i, feat in enumerate(layer):
            if i >= 300:
                break
            geom = feat.GetGeometryRef()
            if geom:
                for ring in _rings(geom):
                    points = ring.GetPoints()
                    edges.extend(math.dist(a[:2], b[:2]) for a, b in pairwise(points) if a != b)
    layer.ResetReading()
    if edges and min(mesh_raw[:2]) * 10 < median(edges):
        raise ValueError(f"推定間隔 {mesh_raw[:2]} 度が代表辺長 {median(edges):g} 度に比べ極端に小さい。"
                         "座標系と格子を確認して MESH_SIZE を指定してください")
    picked, pick_reason = pick_value_field(fields, value_field)
    ftype = next(f["type"] for f in fields if f["name"] == picked)
    if ftype not in ("Integer", "Integer64", "Real"):
        raise ValueError(f"属性 {picked} は {ftype} です。コード対応を確認し数値列を指定してください。"
                         f"候補: {[f['name'] for f in fields]}")

    count = 0
    sample = []
    block = Counter()
    audit = None
    # auto の判定前は、透明コードと同じ数値（特に 0）も量として有効な可能性がある。
    missing = Counter()
    missing_ids = {False: [], True: []}
    field_index = defn.GetFieldIndex(picked)
    for feat in layer:
        value = feat.GetField(field_index)
        geom = feat.GetGeometryRef()
        if value is not None and (geom is None or geom.IsEmpty()):
            transparent = legend is not None and value == legend.nodata_rank
            missing[transparent] += 1
            if len(missing_ids[transparent]) < 10:
                missing_ids[transparent].append(feat.GetFID())
        elif verify and matched and geom is not None:
            check_grid(geom, (raw_extent[0], raw_extent[2]), matched["side_m"], path, feat.GetFID())
        if count < sample_limit:
            sample.append(value)
        block[value] += 1
        count += 1
        if count % sample_limit == 0:
            if audit is None:
                kind, kind_reason = classify_value_kind(ftype, sample, value_kind)
                audit = ValueAudit(kind, tile_type, legend, factor, offset)
            audit.add(block)
            block.clear()
    if audit is None:
        kind, kind_reason = classify_value_kind(ftype, sample, value_kind)
        audit = ValueAudit(kind, tile_type, legend, factor, offset)
    audit.add(block)
    checked = audit.finish()
    if kind == "rank":
        missing.pop(True, None)
        missing_ids[True].clear()
    if missing:
        ids = ", ".join(f"FID={fid}" for fid in (missing_ids[False] + missing_ids[True])[:10])
        raise ValueError(f"{path} 有効な値に対して図形がないか空です。計 {sum(missing.values()):,} 件。{ids}。"
                         f"除外した NULL 値 {checked['null']:,} 件、透明コード {checked['nodata']:,} 件")
    if verify and not matched:
        raise SystemExit(f"投影格子の間隔を特定できない。MESH_SIZE を明示すること。{path}")
    vals = [v for v in sample if v is not None]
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
        "driver": ds.GetDriver().ShortName,
        "src_encoding": encoding,
        "src_encoding_reason": encoding_reason,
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
        # 従来の標本統計を維持する。全件のチェック結果は checked に分ける。
        "value_sampled": len(sample),
        "value_truncated": len(sample) < count,
        "null_count": len(sample) - len(vals),
        "checked": checked,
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
    inputs = result["mlit"]["counts"] if "mlit" in result else result["files"]
    a(f"- ファイル数: {len(inputs)}")
    if "equal_overlap_pairs" in result:
        a(f"- 同じ値で内部が重なる地物の組数　{result['equal_overlap_pairs']:,} 組。異なる値の競合なし。")
    a("")
    if info := result.get("mlit"):
        a(f"## 電子化ガイドライン 第{info['guideline']}版に基づく入力検査")
        a("")
        a(f"- {info['hazard']}　{info['role']}　{info['field']} {info['unit']}")
        a(f"- 3次メッシュの {info['division']} 分割。全件で四隅とコードを照合し、重複なし。")
        for path, count in info["counts"].items():
            a(f"- `{path}`　{count:,} 件")
        if meta := info["metadata"]:
            a(f"- 配布情報　`{meta['path']}`　" +
              "、".join(f"{k}={v}" for k, v in meta.items() if k != "path"))
        for note in info["notes"]:
            a(f"- 注意　{note}")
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
    source = result["files"][0]["crs"]
    source_label = source["name"] if source["wkt"] else d["srs"]
    a(f"| 入力 CRS | {source_label} | {d['srs_reason']} |")
    geographic_grid = d["grid_srs"] == "EPSG:4326"
    grid = "経緯度格子でラスタライズ" if geographic_grid else "元の投影座標でラスタライズ"
    grid_label = source_label if d["grid_srs"] == d["srs"] else d["grid_srs"]
    a(f"| 変換用 CRS | {grid_label} | {grid} |")
    a("")

    if d["representation"] == "category":
        a("> 順序を持たない区分です。区分コードごとに色を指定し、重複する区域は別レイヤーに分けます。")
        a("")
    elif d["value_kind"] == "depth":
        a("> 元データが実数値なので、**パレットPNG・数値PNG のどちらでも出力できる**。")
        a("> `TILE_TYPE` で選ぶ。既定は `numeric`（指定の係数とオフセットで量子化）。")
        a("")
    else:
        a("> 元データが離散ランクなので、出力は**パレットPNGに限られる**。")
        a("> ランク値から元の実数値は復元できないため、数値PNGにする意味がない。")
        a("")

    if "indicator" in result:
        info = result["indicator"]
        a("## 指標")
        a("")
        a(f"- {info['hazard']}　{info['name']}（{info['representation']}）")
        if info.get("unit"):
            note = {"inferred": "（推定）", "documented": "（公表資料）"}.get(info.get("unit_status"), "")
            a(f"- 単位　{info['unit']}{note}")
        for key, label in (("time_reference", "時間の基準"), ("edition", "版"),
                           ("scenario", "想定条件"), ("source", "根拠")):
            if key in info:
                a(f"- {label}　{info[key]}")
        a("")

    if "forcing" in result:
        rain = result["forcing"]
        area = "公表図に記載なし" if rain["area_km2"] is None else f"{rain['area_km2']:g} km²"
        a("## 前提降雨")
        a("")
        a(f"- {rain['scenario']}（{rain['region']}）　対象面積 {area}")
        a(f"- {rain['duration_hr']:g}時間雨量 {rain['rainfall_mm']:g} mm")
        if "rainfall_1h_mm" in rain:
            a(f"- 1時間雨量 {rain['rainfall_1h_mm']:g} mm")
        a(f"- [採用値の公表資料]({rain['source']})　[検算用の地域別降雨表]({RAINFALL_SOURCE})")
        for warning in result["forcing_warnings"]:
            a(f"- **警告**　{warning}")
        a("")

    a("## 解像度")
    a("")
    step = d["grid_step"]
    dims = d["grid_size"]
    unit = "度" if geographic_grid else "m"
    gen = result["generation"]
    a(f"- ラスタライズ間隔　{step[0]:.10g} × {step[1]:.10g} {unit}")
    a(f"- 拡大前の想定画素数　{dims[0]:,} × {dims[1]:,} px")
    a(f"- GDAL {gen['gdal']}　{gen['tiler']}（既定方式）　{gen['upscale']}倍　最大・下位ZLとも nearest")
    a("")
    a("| ZL | タイル解像度 (m/px) | ラスタライズ間隔との比 |")
    a("|----|--------------------|------------------|")
    mesh_m = d.get("mesh_side_m")
    for z in range(max(0, d["max_zoom"] - 4), d["max_zoom"] + 2):
        res = tile_resolution(z, d["center_lat"])
        ratio = f"{mesh_m / res:.2f} px" if mesh_m else "—"
        mark = "  ← 採用" if z == d["max_zoom"] else ""
        a(f"| {z} | {res:.3f} | {ratio}{mark} |")
    a("")
    a(f"※ 計算基準緯度: {d['center_lat']:.4f}°（データ範囲の中心）")
    a("")

    a("## 正規化したメッシュ" if result.get("mlit") else "## ファイル別")
    a("")
    for f in result["files"]:
        display = "inspect/mlit.gpkg" if result.get("mlit") else os.path.relpath(f['path'], result['src_dir'])
        a(f"### `{display}`")
        a("")
        a(f"- レイヤ: `{f['layer']}` / {f['geometry_type']} / {f['feature_count']} フィーチャ")
        if f.get("src_encoding"):
            a(f"- DBF の文字コード　{f['src_encoding']}（{f['src_encoding_reason']}）")
        crs = f["crs"]
        crs_id = f"{crs['authority']}:{crs['code']}" if crs["code"] else "コードなし"
        a(f"- CRS: {crs_id} ({crs['name']})")
        e = f["extent"]
        a(f"- 範囲: {e['minx']:.5f}, {e['miny']:.5f} 〜 {e['maxx']:.5f}, {e['maxy']:.5f}")
        attributes = ", ".join(f"{x['name']} ({x['type']})" for x in f["fields"])
        a(f"- 属性: {attributes}")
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
        check = f["checked"]
        a(f"- 全件検査　有効 {check['valid']:,} 件、NULL {check['null']:,} 件、"
          f"透明コード {check['nodata']:,} 件。値域 {check['minimum']} 〜 {check['maximum']}")
        if "codes" in check:
            a(f"- 全件の区分別件数　{check['codes']}")
        if "positive_to_zero" in check:
            a(f"- 数値PNGで正から0への丸め　{check['positive_to_zero']:,} 件")
            if check["positive_to_zero"]:
                a("- **警告**　正の値が0になります。刻み幅と数値PNGの表現範囲を確認してください。")
        if "rank_changes" in check:
            a(f"- 丸めによる区分変更の見込み　{check['rank_changes']:,} 件")
        if f["mesh"]:
            m = f["mesh"]
            matched = m["matched"]["name"] if m["matched"] else "規定の細分メッシュに一致せず"
            a(f"- 座標間隔: {mesh_step_label(m)} → {matched}")
        else:
            a("- 座標間隔: 判定できず（頂点が少ない、または格子状でない）")
        a("")
    return "\n".join(L) + "\n"


def parse_args(argv):
    ap = argparse.ArgumentParser(description="ハザードマップ入力データの検査")
    ap.add_argument("src_dir")
    ap.add_argument("--dataset-id", required=True)
    ap.add_argument("--pattern", default=None, help="ファイル名に含まれる文字列で絞り込む")
    ap.add_argument("--mlit-file", help="電子化ガイドラインの原典。入力フォルダからの相対パス")
    ap.add_argument("--src-encoding", default="auto")
    ap.add_argument("--value-field", default="auto")
    ap.add_argument("--value-kind", default="auto", choices=["auto", "rank", "depth", "quantity", "category"])
    ap.add_argument("--tile-type", default="auto", choices=["auto", "palette", "numeric"])
    ap.add_argument("--rankdef")
    ap.add_argument("--factor", type=float)
    ap.add_argument("--offset", type=float, default=0)
    ap.add_argument("--unit")
    ap.add_argument("--indicator", nargs=7, metavar=("HAZARD", "NAME", "BASIS", "TIME",
                                                     "EDITION", "SOURCE", "SCENARIO"))
    ap.add_argument("--upscale", type=int, default=2)
    ap.add_argument("--resampling", choices=["near", "nearest"], default="near")
    ap.add_argument("--min-zoom", type=int, default=9)
    ap.add_argument("--max-zoom", default="auto")
    ap.add_argument("--max-zoom-margin", type=int, default=3,
                    help="ネイティブZLに加算する段数。既定3はメッシュ1辺が約8pxになる")
    ap.add_argument("--max-zoom-cap", type=int, default=18)
    ap.add_argument("--mesh-size", default="auto", help="'auto' または 1辺のメートル数")
    ap.add_argument("--srs", default="auto")
    ap.add_argument("--raster-grid", choices=["auto", "geographic"], default="auto")
    ap.add_argument("--forcing", nargs=7, metavar=("SCENARIO", "REGION", "HOURS", "AREA",
                                                    "MM", "SOURCE", "MM_1H"))
    ap.add_argument("-o", "--outdir", required=True)
    return ap.parse_args(argv)


def main(argv=None):
    a = parse_args(argv)
    if a.mlit_file:
        os.makedirs(a.outdir, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=a.outdir) as stage:
            return run_inspection(a, stage)
    return run_inspection(a)


def run_inspection(a, stage=None):

    try:
        if a.indicator and a.forcing:
            check_scenarios(a.indicator[6], a.forcing[0])
        forcing, warnings = check_forcing(*a.forcing) if a.forcing else (None, [])
    except (ValueError, OSError) as exc:
        raise SystemExit(f"前提降雨の設定を確認してください。{exc}") from exc
    for warning in warnings:
        print(f"警告: {warning}", file=sys.stderr)

    mlit = None
    try:
        legend = rankdef.load(a.rankdef) if a.rankdef else None
        if a.mlit_file:
            requested = a.value_field
            path, mlit = mlit_input.inspect_source(a, legend, stage)
            mlit["requested_field"] = requested
            paths = [path]
        else:
            paths = list_inputs(a.src_dir, a.pattern)
            if not paths:
                raise SystemExit(f"入力が見つからない: {a.src_dir} (pattern={a.pattern})")
            unsupported = [p for p in paths if p.lower().endswith(".gml")]
            if unsupported:
                raise ValueError(f"GML は対象外です。GeoJSON などへ事前変換し、元の GML を入力対象から外してください。"
                                 f"{', '.join(unsupported)}")
            if a.factor is None:
                a.factor = 0.01
            if a.unit is None:
                a.unit = "m"
        if legend and legend.kind == "category" and a.value_kind != "category":
            raise ValueError("順序のない区域区分の凡例には VALUE_KIND=category を指定してください")
        files = []
        for path in paths:
            try:
                files.append(inspect_file(
                    path, a.value_field, a.value_kind, src_srs=a.srs,
                    auto_grid=a.raster_grid == "auto" and a.mesh_size == "auto",
                    tile_type=a.tile_type, legend=legend, factor=a.factor, offset=a.offset,
                    division=mlit and mlit["division"], src_encoding=a.src_encoding))
            except (ValueError, SystemExit) as exc:
                if str(path) in str(exc):
                    raise
                raise ValueError(f"{path}: {exc}") from exc
    except (ValueError, OSError, RuntimeError, LookupError) as exc:
        raise SystemExit(f"入力検査で変換を中止しました。{exc}") from exc
    if len({(f["crs"]["authority"], f["crs"]["code"], f["crs"]["wkt"]) for f in files}) != 1:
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

    # 値種別と出力の組み合わせは ValueAudit で検査済み。
    if a.tile_type != "auto":
        tile_type, tile_reason = a.tile_type, "設定で明示指定"
    elif value_kind == "rank":
        tile_type, tile_reason = "palette", "元データが離散ランクのため（数値PNGは選べない）"
    else:
        tile_type, tile_reason = "numeric", "元データが実数値のため（パレットPNGも選択可）"

    representation = ("category" if a.value_kind == "category" else
                      "rank" if value_kind == "rank" else "quantity")
    unit = a.unit if tile_type == "numeric" else legend.unit
    if tile_type == "numeric" and legend and (legend.unit != unit or not legend.intervals):
        raise SystemExit("数値PNGの比較用凡例には同じ単位としきい値が必要です。不要なら RANK_DEF を空にしてください")
    # 標準メッシュはコードと四隅を検査済み。同じコードは同値でも不許可。
    if not mlit:
        try:
            equal_pairs = check_overlaps(files, representation, legend.nodata_rank if value_kind == "rank" else None)
        except (ValueError, RuntimeError, sqlite3.Error) as exc:
            raise SystemExit(f"地物の重なりの検査で変換を中止しました。{exc}") from exc

    try:
        indicator = indicator_metadata(*(a.indicator or [""] * 7), representation=representation,
                                       unit=unit)
    except ValueError as exc:
        raise SystemExit(f"指標の設定を確認してください。{exc}") from exc

    # CRS
    crs0 = files[0]["crs"]
    if a.srs != "auto":
        srs, srs_reason = a.srs, "設定で明示指定"
    elif crs0["code"]:
        srs = f"{crs0['authority']}:{crs0['code']}"
        srs_reason = f"入力に埋め込まれた CRS ({crs0['name']})"
    else:
        # 自治体が独自の投影定義を配布することがある。近似するEPSGには置き換えない。
        srs = crs0["wkt"]
        srs_reason = f"入力のWKTを保持（{crs0['name']}、EPSGコードなし）"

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
            division = round(30.0 / m["matched"]["lat_sec"])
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

    source_sizes = {f["mesh"]["matched"]["side_m"]
                    if f["mesh"] and f["mesh"]["matched"] else None for f in files}
    source_size = next(iter(source_sizes)) if len(source_sizes) == 1 else None
    if a.mesh_size != "auto" and not source_size:
        mesh_label = f"ラスタライズ間隔 {mesh_side_m:g} m相当（元の格子幅は未確定）"
    if source_size and source_size != mesh_side_m:
        mesh_label = f"原典 {source_size:g} m、ラスタライズ {mesh_side_m:g} m相当"
    if representation == "category" and a.mesh_size != "auto":
        source_size = None
        mesh_label = f"ラスタライズ間隔 {mesh_side_m:g} m相当（区域ポリゴン）"
        mesh_reason = "出力格子に指定した間隔。原典のメッシュ解像度は不明"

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

    if not projected and (not lon_step or not lat_step):
        raise SystemExit("格子間隔を判定できません。元の解像度を確認し MESH_SIZE を指定してください")
    if a.upscale < 1:
        raise SystemExit("UPSCALE は正の整数を指定してください")
    if projected:
        width = round((grid_bounds[2] - grid_bounds[0]) / mesh_side_m)
        height = round((grid_bounds[3] - grid_bounds[1]) / mesh_side_m)
        spacing = [mesh_side_m, mesh_side_m]
    elif mlit:
        # 検査済みの境界は地域メッシュの整数格子。-tap で端数を外側に
        # 丸め直すと、割り算の誤差だけで空の行・列が追加されることがある。
        spacing = [lon_step, lat_step]
        limits = [minx / lon_step, miny / lat_step, maxx / lon_step, maxy / lat_step]
        if any(abs(v - round(v)) > 1e-7 for v in limits):
            raise SystemExit("座標変換後の境界が地域メッシュに一致しません。測地系を確認してください")
        left, bottom, right, top = map(round, limits)
        width, height = right - left, top - bottom
        grid_bounds = [left * lon_step, bottom * lat_step, right * lon_step, top * lat_step]
    else:
        width = math.ceil(maxx / lon_step) - math.floor(minx / lon_step)
        height = math.ceil(maxy / lat_step) - math.floor(miny / lat_step)
        spacing = [lon_step, lat_step]
    if width < 1 or height < 1 or max(width, height) * a.upscale > 2**31 - 1:
        raise SystemExit(f"想定画素数が不正です（{width} × {height}）。座標系と MESH_SIZE を確認してください")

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
            "representation": representation,
            "nodata_rank": legend.nodata_rank if tile_type == "palette" else None,
            "grid_step": spacing,
            "grid_size": [width, height],
            "source_mesh_side_m": source_size,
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

    if not mlit:
        result["equal_overlap_pairs"] = equal_pairs
    d = result["decisions"]
    if mlit or tile_type == "numeric":
        d.update(num_factor=a.factor, num_unit=a.unit, num_offset=a.offset)
    if mlit:
        result["mlit"] = mlit
        d.update(mesh_reason="電子化ガイドライン共通編 表9〜11のメッシュコードと四隅を全件照合",
                 value_field_reason=f"{mlit['role']} の {mlit['field']} を選択",
                 value_kind_reason="電子化ガイドラインの指標に基づいて決定",
                 srs_reason="電子化ガイドラインの入力検査結果（測地系の注意は上記参照）")
        final = os.path.join(a.outdir, "mlit.gpkg")
        os.replace(paths[0], final)
        files[0]["path"] = final
    result["generation"] = {
        "gdal": gdal.VersionInfo("RELEASE_NAME"), "tiler": "gdal raster tile", "legacy": False,
        "upscale": a.upscale, "resampling": "nearest", "overview_resampling": "nearest",
    }
    if indicator:
        result["indicator"] = indicator
    if forcing:
        result["forcing"] = forcing
        result["forcing_warnings"] = warnings

    os.makedirs(a.outdir, exist_ok=True)
    with open(os.path.join(a.outdir, "inputs.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    with open(os.path.join(a.outdir, "report.md"), "w", encoding="utf-8") as f:
        f.write(build_report(result))

    print(build_report(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
