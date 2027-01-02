"""XYZ と PMTiles で共通の収録範囲・最大ズームの地点照会の検査。"""

import json
import math
from io import BytesIO
from pathlib import Path

SPECS = Path(__file__).resolve().parents[1] / "config/pages-layers.json"
MAX_LAT = math.degrees(math.atan(math.sinh(math.pi)))


def known_points(layer):
    if not SPECS.is_file():
        return []
    return json.loads(SPECS.read_text(encoding="utf-8")).get(layer, {}).get("points", [])


def png_xyz(folder, path):
    rel = Path(path).relative_to(folder).with_suffix("")
    parts = rel.parts
    if len(parts) != 3 or any(not p.isdecimal() or str(int(p)) != p for p in parts):
        raise ValueError(f"XYZ のパスが不正です。{path}")
    return tuple(map(int, parts))


def tile_xy(lon, lat, zoom):
    scale = 2**zoom
    return ((lon + 180) / 360 * scale,
            (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * scale)


class TileCoverage:
    def __init__(self, layer, meta, points=()):
        self.layer = layer
        self.minimum, self.maximum = meta.get("minzoom"), meta.get("maxzoom")
        if (type(self.minimum) is not int or type(self.maximum) is not int
                or not 0 <= self.minimum <= self.maximum <= 30):
            raise ValueError(f"{layer}: ズーム範囲が不正です。{self.minimum}〜{self.maximum}")
        bounds = meta.get("bounds")
        if (not isinstance(bounds, (list, tuple)) or len(bounds) != 4
                or not all(type(v) in (int, float) and math.isfinite(v) for v in bounds)
                or not (-180 <= bounds[0] < bounds[2] <= 180 and -MAX_LAT <= bounds[1] < bounds[3] <= MAX_LAT)):
            raise ValueError(f"{layer}: bounds が不正です。{bounds}")
        west, south, east, north = bounds
        self.left, self.top = tile_xy(west, north, 0)
        self.right, self.bottom = tile_xy(east, south, 0)
        self.highest = -1
        self.opaque = False
        self.pending = {}
        for lon, lat in points:
            if not (west <= lon <= east and south <= lat <= north):
                raise ValueError(f"{layer}: z={self.maximum} の検査地点 {lon}, {lat} が bounds 外です")
            x, y = tile_xy(lon, lat, self.maximum)
            xyz = self.maximum, math.floor(x), math.floor(y)
            pixel = math.floor(x * 256) % 256, math.floor(y * 256) % 256
            self.pending.setdefault(xyz, {})[pixel] = (lon, lat)

    def check_xyz(self, xyz):
        z, x, y = xyz
        if not (self.minimum <= z <= self.maximum and 0 <= x < 2**z and 0 <= y < 2**z):
            raise ValueError(f"{self.layer}: XYZ が範囲外です。{z}/{x}/{y}（z={self.minimum}〜{self.maximum}）")
        scale = 2**z
        if (x >= self.right * scale or x + 1 <= self.left * scale
                or y >= self.bottom * scale or y + 1 <= self.top * scale):
            raise ValueError(f"{self.layer}: {z}/{x}/{y} が bounds と交差しません")

    def observe(self, xyz, image):
        """全座標を調べる。PMTiles の画素は最大ズームの有効性と既知の地点に限り復号する。"""
        self.check_xyz(xyz)
        self.highest = max(xyz[0], self.highest)
        if xyz[0] != self.maximum or (self.opaque and xyz not in self.pending):
            return
        if isinstance(image, bytes):
            from PIL import Image

            with Image.open(BytesIO(image)) as packed:
                image = packed.convert("RGBA")
        if image.size != (256, 256):
            raise ValueError(f"{self.layer}: {xyz} が 256×256 ではありません")
        alpha = image.getchannel("A")
        if alpha.getextrema()[1] == 255:
            self.opaque = True
        for pixel, point in self.pending.pop(xyz, {}).items():
            if alpha.getpixel(pixel) != 255:
                raise ValueError(f"{self.layer}: z={self.maximum} の既知の有効地点 {point} が透明です。{xyz}")

    def finish(self):
        if self.highest != self.maximum:
            raise ValueError(f"{self.layer}: 最大ズーム z={self.maximum} が未収録です。実際の最大値 {self.highest}")
        if not self.opaque:
            raise ValueError(f"{self.layer}: 最大ズーム z={self.maximum} に有効画素がありません")
        if self.pending:
            (z, x, y), points = next(iter(self.pending.items()))
            point = next(iter(points.values()))
            raise ValueError(f"{self.layer}: 既知の有効地点 {point} のタイル {z}/{x}/{y} が未収録です")


def checked_tiles(read, header, meta, layer, points):
    """元 PNG がない公開準備時にもヘッダーと実収録内容の両方を検査する。"""
    from pmtiles.reader import all_tiles

    coverage = TileCoverage(layer, meta, points)
    if header["max_zoom"] != coverage.maximum:
        raise ValueError(f"{layer}: 最大ズーム z={coverage.maximum} と PMTiles ヘッダー "
                         f"z={header['max_zoom']} が一致しません")
    count = 0
    for xyz, data in all_tiles(read):
        if data[12:16] != b"VP8L":
            raise ValueError(f"{layer}: {xyz} が可逆 WebP ではありません")
        coverage.observe(xyz, data)
        count += 1
        yield xyz, data
    coverage.finish()
    if count != header["addressed_tiles_count"]:
        raise ValueError(f"{layer}: PMTiles の収録枚数がヘッダーと一致しません")
