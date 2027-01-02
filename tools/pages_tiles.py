"""ローカルで検証済みの PMTiles を版ごとにまとめ、Pages で同じファイルを使う。"""

import argparse
import hashlib
import json
import math
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from tile_coverage import SPECS
from value_checks import check_metadata

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "config/pages-tiles.json"
INDEX = "datasets.json"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8", newline="\n")


def digest(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"通常ファイルが必要です: {path}")
    with path.open("rb") as fp:
        return hashlib.file_digest(fp, "sha256").hexdigest()


def check_ids(tag, ids):
    if not re.fullmatch(r"tiles-\d{4}-\d{2}-\d{2}\.[1-9]\d*", tag):
        raise ValueError(f"タグは tiles-YYYY-MM-DD.N の形式で指定してください: {tag}")
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("公開レイヤーが空か重複しています")
    for name in ids:
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", name):
            raise ValueError(f"不正なレイヤー名: {name}")


def assets(config):
    layers = config["layers"]
    check_ids(config["tag"], layers)
    files = {INDEX: config["datasets_sha256"]}
    for name, checksum in layers.items():
        files[f"{name}.pmtiles"] = checksum
    for name, checksum in files.items():
        if not re.fullmatch(r"[0-9a-f]{64}", checksum):
            raise ValueError(f"不正な SHA-256: {name}")
    return files


def finite_number(value):
    return type(value) in (float, int) and math.isfinite(value)


def specifications(ids):
    """ダウンロード先・ファイル名・生成したメタデータとは独立した公開条件。"""
    specs = read_json(SPECS)
    for name in ids:
        spec = specs.get(name)
        if not spec or not isinstance(spec, dict):
            raise ValueError(f"{name}: 公開条件が {SPECS.name} にありません")
        if (not all(isinstance(spec.get(k), str) and spec[k] for k in ("hazard", "indicator"))
                or not isinstance(spec.get("unit"), str) or spec.get("tile_type") not in ("numeric", "palette")):
            raise ValueError(f"{name}: 災害種別・指標・単位・形式を確認してください")
        points = spec.get("points")
        if (not isinstance(points, list) or not points or
                any(not isinstance(p, list) or len(p) != 2 or
                    not all(map(finite_number, p)) for p in points)):
            raise ValueError(f"{name}: 検査地点を経度・緯度の順で指定してください")
        if spec["tile_type"] == "numeric" and (
                not all(finite_number(spec.get(k)) for k in ("factor", "offset"))
                or spec["factor"] <= 0):
            raise ValueError(f"{name}: 公開条件の係数・オフセットを確認してください")
    return specs


def check_layer(name, spec, meta):
    indicator = meta.get("indicator") or {}
    dp = meta.get("datapng") or {}
    if not isinstance(indicator, dict) or not isinstance(dp, dict):
        raise TypeError(f"{name}: indicator または datapng の形式が不正です")
    actual = {"hazard": indicator.get("hazard"), "indicator": indicator.get("name"),
              "unit": indicator.get("unit", ""), "tile_type": dp.get("tile_type")}
    if spec["tile_type"] == "numeric":
        encoding = dp.get("numeric")
        if isinstance(encoding, dict):
            actual.update(factor=encoding.get("factor"), offset=encoding.get("offset"))
    else:
        encoding = meta.get("legend")
    for field, value in actual.items():
        if value != spec[field] or isinstance(value, bool):
            raise ValueError(f"{name}: {field} の期待値 {spec[field]!r}、実際の値 {value!r}")
    if not encoding or not isinstance(encoding, dict):
        raise ValueError(f"{name}: 復号設定の期待値 {spec['tile_type']!r}、実際の値 {encoding!r}")
    if encoding.get("unit", "") != spec["unit"]:
        raise ValueError(f"{name}: 復号単位の期待値 {spec['unit']!r}、実際の値 {encoding.get('unit')!r}")
    if encoding.get("indicator", indicator) != indicator:
        raise ValueError(f"{name}: 凡例の指標の期待値 {indicator!r}、実際の値 {encoding['indicator']!r}")


def verify(config, folder):
    files = assets(config)
    for name, checksum in files.items():
        if digest(folder / name) != checksum:
            raise ValueError(f"SHA-256 が一致しません: {name}")
    rows = read_json(folder / INDEX)["datasets"]
    if [row["id"] for row in rows] != list(config["layers"]):
        raise ValueError("datasets.json の公開対象または順序が設定と異なります")
    specs = specifications(config["layers"])
    for row in rows:
        if (row["pmtiles"] != row["id"] + ".pmtiles" or row["metadata"]["format"] != "webp"
                or "tilejson" in row):
            raise ValueError(f"datasets.json のファイル指定が不正です: {row['id']}")
        check_layer(row["id"], specs[row["id"]], row["metadata"])
        check_metadata(row["metadata"])
    return files


def metadata(path, *, points=(), spec=None):
    # この依存はローカルでの公開準備時だけ必要。配信時はファイル全体のハッシュを使う。
    from pmtiles.reader import Reader
    from pmtiles.tile import TileType
    from tile_coverage import checked_tiles

    with path.open("rb") as fp:
        def read(offset, length):
            fp.seek(offset)
            return fp.read(length)

        archive = Reader(read)
        header = archive.header()
        if header["tile_type"] != TileType.WEBP or not header["addressed_tiles_count"]:
            raise ValueError(f"WebP タイルがありません: {path}")
        meta = archive.metadata()
        if spec is not None:
            check_layer(path.stem, spec, meta)
            points = spec["points"]
        check_metadata(meta)
        for _ in checked_tiles(read, header, meta, path.stem, points):
            pass
        return meta


def prepare(source, folder, tag, ids):
    """公開対象だけを空のフォルダーに集め、一覧は各 PMTiles のメタデータから作る。"""
    check_ids(tag, ids)
    specs = specifications(ids)
    if folder.exists():
        raise FileExistsError(folder)
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        staging = Path(tmp) / "bundle"
        staging.mkdir()
        rows = []
        layers = {}
        for name in ids:
            file = f"{name}.pmtiles"
            src, dst = source / file, staging / file
            if src.is_symlink() or not src.is_file():
                raise ValueError(f"公開元に通常ファイルが必要です: {src}")
            shutil.copyfile(src, dst)
            rows.append({"id": name, "pmtiles": file, "metadata": metadata(dst, spec=specs[name])})
            layers[name] = digest(dst)
        write_json(staging / INDEX, {"datasets": rows})
        config = {"tag": tag, "datasets_sha256": digest(staging / INDEX), "layers": layers}
        verify(config, staging)
        staging.rename(folder)
    return config


def install(config, site):
    """公開時にだけ実行。全ファイルの検査が済むまでビューワの出力先に触れない。"""
    files = assets(config)
    if not (site / "index.html").is_file() or (site / INDEX).exists() or any(site.glob("*.pmtiles")):
        raise ValueError("タイルが入っていないビューワのビルド先を指定してください")
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        args = ["gh", "release", "download", config["tag"], "--dir", tmp]
        for name in files:
            args.extend(["--pattern", name])
        subprocess.run(args, check=True)
        verify(config, folder)
        for name in files:
            shutil.copyfile(folder / name, site / name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    prepare_cmd = commands.add_parser("prepare", help="リリース用フォルダーを新規作成し、設定を更新")
    prepare_cmd.add_argument("tag")
    prepare_cmd.add_argument("source", type=Path, help="検証済みの PMTiles があるフォルダー")
    prepare_cmd.add_argument("folder", type=Path)
    prepare_cmd.add_argument("--layers", nargs="+", help="公開対象を変更するときだけ全 ID を指定")
    commands.add_parser("verify", help="リリース用ファイルを照合").add_argument("folder", type=Path)
    commands.add_parser("install", help="リリースを取得してビューワに追加").add_argument("site", type=Path)
    args = parser.parse_args()
    if args.command == "prepare":
        ids = args.layers or list(read_json(CONFIG)["layers"])
        config = prepare(args.source, args.folder, args.tag, ids)
        write_json(CONFIG, config)
    else:
        config = read_json(CONFIG)
        if args.command == "verify":
            verify(config, args.folder)
        else:
            install(config, args.site)
    print(f"{config['tag']}: {len(config['layers'])} layers")


if __name__ == "__main__":
    main()
