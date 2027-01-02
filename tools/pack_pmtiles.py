"""XYZのPNGを可逆WebPに変換し、レイヤー別のPMTilesと配信用の一覧を作る。"""

import argparse
import json
import os
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from make_dataset_index import scan
from PIL import Image, features
from pipeline_state import check_output
from pmtiles.reader import Reader
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import write
from tile_coverage import TileCoverage, checked_tiles, known_points, png_xyz
from value_checks import check_metadata


def tile_paths(folder, meta=None):
    """PMTilesのタイルID順に並べ、近くのタイルをまとめて書く。"""
    coverage = TileCoverage(folder.parent.name, meta if meta is not None else archive_metadata(folder))
    tiles = []
    for path in folder.rglob("*.png"):
        xyz = png_xyz(folder, path)
        coverage.check_xyz(xyz)
        tiles.append((zxy_to_tileid(*xyz), xyz, path))
    if not tiles:
        raise ValueError(f"{folder}: 最大ズーム z={coverage.maximum} を含む PNG がありません")
    return sorted(tiles)


def encode(tile):
    tile_id, _, path = tile
    with Image.open(path) as image:
        if image.format != "PNG" or image.size != (256, 256):
            raise ValueError(f"256×256のPNGが必要: {path}")
        buf = BytesIO()
        # 透明部分のRGBも保存する。quality=100だけでは可逆にならない。
        image.convert("RGBA").save(buf, "WEBP", lossless=True, exact=True)
    return tile_id, buf.getvalue()


def archive_metadata(folder):
    meta = json.loads((folder / "tiles.json").read_text(encoding="utf-8"))
    if meta["format"] != "png" or meta.get("scheme", "xyz") != "xyz":
        raise ValueError(f"XYZのPNGタイルが必要: {folder}")
    check_metadata(meta)
    # 配信先ではXYZと凡例ファイルを使わず、アーカイブだけで解釈できるようにする。
    meta.pop("tiles")
    meta.pop("tilejson", None)
    meta["format"] = "webp"
    dp = meta["datapng"]
    if dp["tile_type"] == "palette":
        dp.pop("legend", None)
        meta["legend"] = json.loads((folder / "legend.json").read_text(encoding="utf-8"))
    # 別の指標の凡例や古い数値設定を、正しいタイルと組み合わせて配信しない。
    if info := meta.get("indicator"):
        spec = meta["legend"] if dp["tile_type"] == "palette" else dp["numeric"]
        if (not isinstance(spec, dict) or spec.get("indicator", info) != info
                or spec.get("unit", "") != info.get("unit", "")):
            raise ValueError(f"指標または単位がTileJSONと一致しません。Step 5 を確認してください: {folder}")
    return meta


def archive_header(meta):
    west, south, east, north = meta["bounds"]
    lon, lat, zoom = meta["center"]
    return {
        "tile_type": TileType.WEBP,
        "tile_compression": Compression.NONE,
        "min_lon_e7": round(west * 1e7),
        "min_lat_e7": round(south * 1e7),
        "max_lon_e7": round(east * 1e7),
        "max_lat_e7": round(north * 1e7),
        "center_lon_e7": round(lon * 1e7),
        "center_lat_e7": round(lat * 1e7),
        "center_zoom": zoom,
    }


def verify(path, tiles, meta, layer=None, points=()):
    """重複排除されたタイルも展開して、全座標と透明部分を含む全画素を比較する。"""
    with path.open("rb") as src:
        def read(offset, length):
            src.seek(offset)
            return src.read(length)

        archive = Reader(read)
        header = archive.header()
        if (header["tile_type"] != TileType.WEBP or
                header["addressed_tiles_count"] != len(tiles) or archive.metadata() != meta):
            raise ValueError(f"PMTilesの形式・枚数・メタデータが不一致: {path}")
        packed_tiles = checked_tiles(read, header, meta, layer or path.stem, points)
        for (_, expected, png), (xyz, data) in zip(tiles, packed_tiles, strict=True):
            if xyz != expected:
                raise ValueError(f"座標が不一致: {png}")
            with Image.open(png) as original, Image.open(BytesIO(data)) as packed:
                if (original.size != packed.size or
                        original.convert("RGBA").tobytes() != packed.convert("RGBA").tobytes()):
                    raise ValueError(f"PMTiles内の画素が元PNGと不一致: {png}")


def pack(folder, target, *, points=()):
    check_output(folder)
    meta = archive_metadata(folder)
    tiles = tile_paths(folder, meta)
    layer = folder.parent.name
    with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        path = Path(tmp.name)
    try:
        with write(path) as writer, ThreadPoolExecutor(max_workers=min(8, os.cpu_count() or 1)) as pool:
            # 全画像の圧縮結果を同時にメモリに保持しない。
            for start in range(0, len(tiles), 256):
                for tile_id, data in pool.map(encode, tiles[start:start + 256]):
                    writer.write_tile(tile_id, data)
            writer.finalize(archive_header(meta), meta)
        verify(path, tiles, meta, layer, [*known_points(layer), *points])
        path.replace(target)
    finally:
        path.unlink(missing_ok=True)
    print(f"{target.name}: {len(tiles):,} 枚の座標・RGBA一致、{target.stat().st_size:,} バイト", flush=True)
    return meta


def build(output, site):
    if not features.check("webp"):
        raise RuntimeError("WebPに対応したPillowが必要です")
    datasets = []
    site.mkdir(parents=True, exist_ok=True)
    for entry in scan(output):
        name = entry["id"]
        target = site / f"{name}.pmtiles"
        meta = pack((output / entry["tilejson"]).parent, target)
        # レイヤー選択前に全アーカイブを開かずに済むよう、同じメタデータを一覧にも格納する。
        datasets.append({"id": name, "pmtiles": target.name, "metadata": meta})
    if not datasets:
        raise ValueError(f"タイルセットが無い: {output}")
    (site / "datasets.json").write_text(
        json.dumps({"datasets": datasets}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="XYZの入力元（output/）")
    parser.add_argument("site", type=Path, help="PMTilesとdatasets.jsonの出力先")
    args = parser.parse_args()
    build(args.output, args.site)
