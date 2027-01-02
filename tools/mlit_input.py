"""指定された国交省メッシュだけを検査し、変換用の一時入力を作る。"""

import csv
import math
import re
import unicodedata
from pathlib import Path

from mlit_mesh import check_corners
from mlit_tables import (
    DEPTH,
    LEVEL,
    RISK,
    check_labels,
    csv_cells,
    header,
    quantity,
    table_for,
    text_encoding,
)
from osgeo import gdal, ogr, osr


def select_files(root, relative):
    """MAXALL と MAXALL_TIME、全域版と分割版、異なる想定規模を混ぜない。"""
    target = Path(relative)
    if target.is_absolute() or ".." in target.parts or not target.name:
        raise ValueError("MLIT_FILE は SRC_DIR 内の相対パスで指定してください")
    folder = (root / target.parent).resolve()
    if not folder.is_relative_to(root):
        raise ValueError("MLIT_FILE は SRC_DIR の外を参照できません")
    if target.name.upper() == "MAXALL_*.SHP":
        matches = sorted(p for p in folder.iterdir()
                         if re.fullmatch(r"MAXALL_(?:[0-9]{6}|[0-9]{8})\.SHP", p.name, re.IGNORECASE))
        if len({len(p.stem) for p in matches}) > 1:
            raise ValueError("2次メッシュ分割版と3次メッシュ分割版を同じ入力にできません")
    else:
        matches = [p for p in folder.iterdir() if p.name.lower() == target.name.lower()]
        if len(matches) > 1:
            raise ValueError(f"同名の入力が複数あります: {relative}")
    if not matches or any(not p.is_file() or not p.resolve().is_relative_to(root) for p in matches):
        raise ValueError(f"対象ファイルが SRC_DIR 内に見つかりません: {relative}")
    return matches


def metadata_path(root, path):
    """対象のフォルダから上位の METADATA.CSV を探す。他ケースの索引を再帰探索しない。"""
    folder = path.parent
    while True:
        choices = [f for f in folder.iterdir() if f.name.upper() == "METADATA.CSV"]
        if choices:
            if len(choices) > 1 or not choices[0].resolve().is_relative_to(root):
                raise ValueError("METADATA.CSV を一意に特定できません")
            return choices[0]
        if folder == root:
            return None
        folder = folder.parent


def metadata_for(root, path, table, encoding):
    meta = metadata_path(root, path)
    if meta is None:
        return {}
    group = "浸水深(最大包絡)データ" if table.envelope and table.columns == DEPTH else "その他データ"
    wanted = {
        ("識別情報", "地理境界ボックス"): "datum",
        ("識別情報", "単位名称"): "length_unit",
        ("配布情報", f"メッシュサイズ({group})"): "size",
        ("配布情報", f"メッシュ分割数({group})"): "division",
    }
    # 基準水位・水害リスクマップに解析メッシュ（その他データ）の間隔を流用しない。
    if table.columns in (LEVEL, RISK):
        wanted = {k: v for k, v in wanted.items() if k[0] == "識別情報"}
    info = {"path": meta.relative_to(root).as_posix()}
    with meta.open(encoding=text_encoding(meta, encoding), newline="") as src:
        for i, row in enumerate(csv.reader(src), 1):
            if len(row) < 3:
                continue
            key = wanted.get((header(row[0]), header(row[1])))
            if not key or not row[2].strip():
                continue
            value = unicodedata.normalize("NFKC", row[2]).strip()
            if key in info and info[key] != value:
                raise ValueError(f"METADATA.CSV {i}行目: {row[1]} が重複しています")
            info[key] = value
    if info.get("length_unit", "メートル") not in ("メートル", "m"):
        raise ValueError("METADATA.CSV の長さの単位がメートルではありません")
    return info


def _open_shape(path, encoding):
    options = []
    if encoding and encoding != "auto":
        options.append("ENCODING=" + encoding)
    elif not any(path.with_suffix(ext).is_file() for ext in (".cpg", ".CPG")):
        options.append("ENCODING=CP932")
    return gdal.OpenEx(str(path), gdal.OF_VECTOR, allowed_drivers=["ESRI Shapefile"], open_options=options)


def _epsg(layer):
    srs = layer.GetSpatialRef()
    if not srs:
        return None
    if srs.IsGeographic() and srs.GetAuthorityCode(None) in ("4612", "6668"):
        return int(srs.GetAuthorityCode(None))
    raise ValueError(f"緯度経度の地域メッシュが必要です。入力の座標系: {srs.GetName()}")


def source_crs(path, encoding, srs, metadata, notes):
    candidates = set()
    datum = metadata.get("datum")
    if datum:
        epsg = {"JGD2024": 6668, "JGD2011": 6668, "JGD2000": 4612}.get(datum.upper())
        if not epsg:
            raise ValueError(f"METADATA.CSV の地理境界ボックスを確認してください: {datum}")
        candidates.add(epsg)
    if srs != "auto":
        if srs.upper() not in ("EPSG:6668", "EPSG:4612"):
            raise ValueError("MLIT_FILE の SRC_SRS は auto、EPSG:6668 または EPSG:4612 を指定してください")
        candidates.add(int(srs.split(":")[1]))
    if path.suffix.lower() == ".shp":
        with _open_shape(path, encoding) as ds:
            code = _epsg(ds.GetLayer(0))
            if code:
                candidates.add(code)
        if not candidates:
            raise ValueError("SHPの測地系が不明です。原典に基づいて SRC_SRS を指定してください")
    if len(candidates) > 1:
        raise ValueError("METADATA.CSV、SHP、SRC_SRS の測地系が一致しません")
    if not candidates:
        notes.append("測地系の記載がないCSVのため、第5.1版共通編6のJGD2024（EPSG:6668）を使用。原典を確認してください。")
    epsg = next(iter(candidates), 6668)
    if epsg == 4612 or (datum and datum.upper() != "JGD2024"):
        notes.append("旧測地系の互換入力です。第5.1版のJGD2024への適合は示しません。")
    return epsg


def shape_cells(path, table, encoding, epsg):
    split = re.fullmatch(r"MAXALL_([0-9]{6}|[0-9]{8})", path.stem, re.IGNORECASE)
    with _open_shape(path, encoding) as ds:
        layer = ds.GetLayer(0)
        if _epsg(layer) not in (None, epsg):
            raise ValueError(f"{path.name}: 分割ファイルの測地系が一致しません")
        fields = {header(f.GetName()): f for f in layer.schema}
        for key in {"MESH", "地盤高", "浸水深", table.field}:
            if key not in fields or fields[key].GetType() not in (ogr.OFTInteger, ogr.OFTInteger64, ogr.OFTReal):
                raise ValueError(f"{path.name}: 数値列 {key} がありません。属性と SRC_ENCODING を確認してください")
        indices = {key: layer.GetLayerDefn().GetFieldIndex(f.GetName()) for key, f in fields.items()}
        for feat in layer:
            try:
                mesh = feat.GetField(indices["MESH"])
                if mesh is None or not math.isfinite(mesh) or int(mesh) != mesh:
                    raise ValueError("MESH は整数で指定してください")
                code = str(int(mesh))
                if split and not code.startswith(split[1]):
                    raise ValueError(f"分割ファイル名と MESH {code} が一致しません")
                geom = feat.GetGeometryRef()
                if not geom or geom.GetGeometryName() != "POLYGON" or geom.GetGeometryCount() != 1:
                    raise ValueError("1メッシュにつき穴のない四角形が必要です")
                points = [(p[0], p[1]) for p in geom.GetGeometryRef(0).GetPoints()]
                cell = check_corners(code, points, shape=True, legacy=epsg == 4612)
                quantity("地盤高", feat.GetField(indices["地盤高"]))
                depth = quantity("浸水深", feat.GetField(indices["浸水深"]))
                value = depth if table.field == "浸水深" else quantity(table.field, feat.GetField(indices[table.field]))
                yield feat.GetFID(), code, cell, value
            except ValueError as exc:
                raise ValueError(f"{path.name} FID={feat.GetFID()}: {exc}") from exc


def _check_metadata(info, division):
    if "division" in info and float(info["division"]) != division:
        raise ValueError(f"METADATA.CSV のメッシュ分割数と実際の分割数 {division} が一致しません")
    if "size" in info:
        size = info["size"].lower().removesuffix("m")
        if not math.isclose(float(size), 1000 / division):
            raise ValueError("METADATA.CSV のメッシュサイズがメッシュコードと一致しません")


def _write_cells(output, root, paths, table, encoding, epsg, metadata):
    """MESH を整数主キーにして分割ファイル間も含めて二重登録を拒否する。"""
    ref = osr.SpatialReference()
    ref.ImportFromEPSG(epsg)
    ref.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    division = None
    counts = {}
    with ogr.GetDriverByName("GPKG").CreateDataSource(str(output)) as ds:
        layer = ds.CreateLayer("mesh", ref, ogr.wkbPolygon, options=[
            "FID=MESH", "GEOMETRY_NAME=geometry", "SPATIAL_INDEX=NO"])
        layer.CreateField(ogr.FieldDefn(table.field, ogr.OFTInteger if table.columns == RISK else ogr.OFTReal))
        # GeoPackage は初回の書込みまでテーブル作成を遅延する。ロールバックで
        # スキーマまで消えて元の入力エラーが失われないよう先に確定する。
        layer.SyncToDisk()
        feature = ogr.Feature(layer.GetLayerDefn())
        ds.StartTransaction()
        try:
            for path in paths:
                is_csv = path.suffix.lower() == ".csv"
                source = (csv_cells(path, table, encoding) if is_csv else
                          shape_cells(path, table, encoding, epsg))
                count = 0
                for number, code, cell, value in source:
                    if division is None:
                        division = cell.division
                        _check_metadata(metadata, division)
                    if division != cell.division:
                        raise ValueError(f"{path.name} {number}: 異なるメッシュ分割数が混在しています")
                    corners = cell.corners()
                    ring = ogr.Geometry(ogr.wkbLinearRing)
                    for x, y in (*corners, corners[0]):
                        ring.AddPoint_2D(x, y)
                    geom = ogr.Geometry(ogr.wkbPolygon)
                    geom.AddGeometryDirectly(ring)
                    feature.SetGeometryDirectly(geom)
                    feature.SetFID(int(code))
                    if value is None:
                        feature.SetFieldNull(0)
                    else:
                        feature.SetField(0, value)
                    try:
                        layer.CreateFeature(feature)
                    except RuntimeError as exc:
                        if "UNIQUE constraint failed" not in str(exc):
                            raise
                        loc = f"{number}行目" if is_csv else f"FID={number}"
                        raise ValueError(f"{path.name} {loc}: メッシュコード {code} が重複しています") from exc
                    count += 1
                if not count:
                    raise ValueError(f"{path.name} にメッシュがありません")
                counts[path.relative_to(root).as_posix()] = count
            ds.CommitTransaction()
        except Exception:
            ds.RollbackTransaction()
            raise
    return division, counts


def inspect_source(args, legend, stage):
    """Step 1で形式・指標・単位を合わせ、以降は既存の全件値検査へ渡す。"""
    if args.pattern:
        raise ValueError("MLIT_FILE と SRC_PATTERN は併用できません")
    indicator = args.indicator or [""] * 7
    root = Path(args.src_dir).resolve()
    paths = select_files(root, args.mlit_file)
    table = table_for(paths[0].name, indicator[0], args.value_field)
    check_labels(table.hazard, table.field, indicator[1], indicator[3])
    coded = table.columns == RISK
    allowed = ("auto", "rank") if coded else ("auto", "quantity", "depth")
    if args.value_kind not in allowed:
        raise ValueError(f"{table.field} に VALUE_KIND={args.value_kind} は指定できません")
    if coded and (args.tile_type == "numeric" or not legend or legend.kind != "rank" or
                  {item["rank"] for item in legend.ranks} != set(range(1, 8))):
        raise ValueError("浸水頻度は1〜7のコードを持つ凡例とパレット出力が必要です")
    if (args.unit is not None and args.unit != table.unit) or (legend and legend.unit != table.unit):
        raise ValueError(f"{table.field} の単位は {table.unit!r} です。NUM_UNIT と凡例を確認してください")
    if indicator[2] == "inferred":
        raise ValueError("MLIT_FILE はガイドラインで定義された単位を使います")
    args.value_field = table.field
    args.value_kind = "rank" if coded else "quantity"
    args.unit = table.unit
    if args.factor is None:
        args.factor = 1 if table.unit == "分" else 0.001
    indicator[1] = indicator[1] or table.field
    indicator[2] = "documented" if table.unit else ""
    indicator[3] = indicator[3] or table.time_reference
    args.indicator = indicator
    meta = metadata_for(root, paths[0], table, args.src_encoding)
    notes = []
    if not meta:
        notes.append("METADATA.CSV がないため、配布情報との照合を省略しました。")
    epsg = source_crs(paths[0], args.src_encoding, args.srs, meta, notes)
    out = Path(stage) / "mlit.gpkg"
    division, counts = _write_cells(out, root, paths, table, args.src_encoding, epsg, meta)
    if args.mesh_size != "auto" and float(args.mesh_size) != 1000 / division:
        raise ValueError("MESH_SIZE とメッシュコードの格子幅が異なります。auto を指定してください")
    args.mesh_size = "auto"
    return str(out), {
        "guideline": "5.1", "source": args.mlit_file, "role": table.role, "hazard": table.hazard,
        "field": table.field, "unit": table.unit, "division": division, "epsg": epsg,
        "counts": counts, "metadata": meta, "notes": notes,
    }
