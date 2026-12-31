"""浸水想定区域図データ電子化ガイドライン第5.1版 共通編6、表9〜11。"""

import math
from dataclasses import dataclass

# 同じ分割指示符でも13桁と15桁で分割数が異なる。
DIVISIONS = {
    13: {"1": 10, "2": 20, "5": 25, "3": 40, "6": 50, "4": 80, "7": 100},
    15: {"2": 200, "5": 250, "3": 400, "6": 500, "4": 800, "7": 1000},
}


@dataclass(frozen=True, slots=True)
class Cell:
    """3次メッシュの分割数と経緯度の原点からの通算列・行。"""

    division: int
    x: int
    y: int

    def corners(self):
        # P1 南西 → P2 南東 → P3 北東 → P4 北西。隣接辺は同じ整数から生成する。
        west, east = self.x / (80 * self.division), (self.x + 1) / (80 * self.division)
        south, north = self.y / (120 * self.division), (self.y + 1) / (120 * self.division)
        return ((west, south), (east, south), (east, north), (west, north))


def decode(code):
    """メッシュコードを復号する。不正な区画番号を隣のメッシュに繰り上げない。"""
    n = len(code)
    if n not in (8, 9, 10, 11, 13, 15) or not code.isascii() or not code.isdecimal():
        raise ValueError(f"メッシュコードの桁数または文字が不正です: {code!r}")
    if code[4] > "7" or code[5] > "7":
        raise ValueError(f"2次メッシュの区画番号が不正です: {code}")
    y = int(code[:2]) * 80 + int(code[4]) * 10 + int(code[6])
    x = (100 + int(code[2:4])) * 80 + int(code[5]) * 10 + int(code[7])
    if x >= 180 * 80:
        raise ValueError(f"経度が範囲外のメッシュコードです: {code}")

    if n <= 11:
        for quadrant in code[8:]:
            if quadrant not in "1234":
                raise ValueError(f"分割地域メッシュの区画番号が不正です: {code}")
            x = 2 * x + (quadrant in "24")
            y = 2 * y + (quadrant in "34")
        return Cell(2 ** (n - 8), x, y)

    division = DIVISIONS[n].get(code[8])
    if not division:
        raise ValueError(f"分割指示符が不正です: {code}")
    mid = (n + 9) // 2
    row, col = int(code[9:mid]), int(code[mid:])
    if max(row, col) >= division:
        raise ValueError(f"細分化コードが分割数 {division} の範囲外です: {code}")
    return Cell(division, x * division + col, y * division + row)


def check_corners(code, points, *, shape=False, legacy=False):
    """四隅の一致を全件検査。CSVのP1〜4は順序固定、SHPは始点・周回方向が任意。"""
    cell = decode(code)
    expected = cell.corners()
    if shape:
        if len(points) == 5 and points[0] == points[-1]:
            points = points[:-1]
        if len(points) != 4:
            raise ValueError(f"メッシュの四隅で構成されたポリゴンが必要です: {code}")
        # 自己交差する四角形を並べ替えで通さない。
        sw = min(range(4), key=lambda i: sum(points[i]))
        points = points[sw:] + points[:sw]
        if points[1][0] < points[3][0]:
            points = [points[0], *points[:0:-1]]
    # 緯度経度は小数8桁丸め。旧測地系の公開SHPには小数6桁のものがある。
    tolerance = 5.001e-7 if legacy else 5.001e-9
    for i, (actual, wanted) in enumerate(zip(points, expected, strict=True), 1):
        if not all(math.isfinite(a) and abs(a - b) <= tolerance
                   for a, b in zip(actual, wanted, strict=True)):
            raise ValueError(f"メッシュコード {code} と四隅の座標が不一致です。P{i}={actual}、期待値={wanted}")
    return cell
