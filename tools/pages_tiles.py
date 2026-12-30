"""ローカルで検証済みの PMTiles を版ごとにまとめ、Pages で同じファイルを使う。"""

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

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


def verify(config, folder):
    files = assets(config)
    for name, checksum in files.items():
        if digest(folder / name) != checksum:
            raise ValueError(f"SHA-256 が一致しません: {name}")
    rows = read_json(folder / INDEX)["datasets"]
    if [row["id"] for row in rows] != list(config["layers"]):
        raise ValueError("datasets.json の公開対象または順序が設定と異なります")
    for row in rows:
        if (row["pmtiles"] != row["id"] + ".pmtiles" or row["metadata"]["format"] != "webp"
                or "tilejson" in row):
            raise ValueError(f"datasets.json のファイル指定が不正です: {row['id']}")
    return files


def metadata(path):
    # この依存はローカルでの公開準備時だけ必要。配信時はファイル全体のハッシュを使う。
    from pmtiles.reader import Reader
    from pmtiles.tile import TileType

    with path.open("rb") as fp:
        def read(offset, length):
            fp.seek(offset)
            return fp.read(length)

        archive = Reader(read)
        header = archive.header()
        if header["tile_type"] != TileType.WEBP or not header["addressed_tiles_count"]:
            raise ValueError(f"WebP タイルがありません: {path}")
        return archive.metadata()


def prepare(source, folder, tag, ids):
    """公開対象だけを空のフォルダーに集め、一覧は各 PMTiles のメタデータから作る。"""
    check_ids(tag, ids)
    folder.mkdir(parents=True, exist_ok=False)
    rows = []
    layers = {}
    for name in ids:
        file = f"{name}.pmtiles"
        src, dst = source / file, folder / file
        if src.is_symlink() or not src.is_file():
            raise ValueError(f"公開元に通常ファイルが必要です: {src}")
        shutil.copyfile(src, dst)
        rows.append({"id": name, "pmtiles": file, "metadata": metadata(dst)})
        layers[name] = digest(dst)
    write_json(folder / INDEX, {"datasets": rows})
    config = {"tag": tag, "datasets_sha256": digest(folder / INDEX), "layers": layers}
    verify(config, folder)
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
