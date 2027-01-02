"""生成したタイルがグリッドPNGタイル仕様に適合しているかを検証する.

パレットPNGタイルの検証:
  * 不透明ピクセルの RGB がすべて legend.json のいずれかの項目に一致すること
  * 半透明（不透明度が 0 でも 255 でもない）ピクセルが無いこと

    縮小方法に average / bilinear を使うと、下位ZLで凡例に無い中間色が生まれ、
    ピクセル値から凡例項目を引けなくなる。この検証はそれを検出するためにある。

数値PNGタイルの検証:
  * 復号した値が指定した範囲に収まること
  * 半透明ピクセルが無いこと

全ZLを走査するので、下位ZLの縮小で仕様を外していないかまで確認できる。
"""

import argparse
import json
import os
import sys
from collections import Counter
from functools import wraps
from pathlib import Path

import numpy as np
from PIL import Image
from pipeline_state import check_output
from tile_coverage import TileCoverage, known_points, png_xyz
from value_checks import check_metadata


def iter_tiles(tiles_dir, ext="png"):
    for root, _dirs, files in os.walk(tiles_dir):
        for name in sorted(files):
            if name.lower().endswith("." + ext):
                yield os.path.join(root, name)


def zoom_of(path, tiles_dir):
    rel = os.path.relpath(path, tiles_dir)
    head = rel.split(os.sep)[0]
    return int(head) if head.isdigit() else -1


def load_rgba(path, coverage=None, xyz=None):
    with Image.open(path) as image:
        rgba = image.convert("RGBA")
        if coverage:
            if image.size != (256, 256):
                raise ValueError(f"256×256 のタイルが必要です。{path}")
            coverage.observe(xyz, rgba)
        return np.asarray(rgba)


def checked_images(tiles_dir, ext, points, meta=None):
    folder = Path(tiles_dir).resolve()
    check_output(folder)
    if meta is None:
        meta = json.loads((folder / "tiles.json").read_text(encoding="utf-8"))
    check_metadata(meta)
    layer = folder.parent.name if folder.name == "tiles" else folder.name
    coverage = TileCoverage(layer, meta, [*known_points(layer), *points])
    for path in iter_tiles(folder, ext):
        yield path, load_rgba(path, coverage, png_xyz(folder, path))
    coverage.finish()


def report_errors(validate):
    """CLI と Python からの検査で同じ終了コードを返す。"""
    @wraps(validate)
    def run(*args, **kwargs):
        try:
            return validate(*args, **kwargs)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            print(f"NG: {exc}\n判定: FAIL")
            return 1

    return run


@report_errors
def validate_palette(tiles_dir, legend_path, ext="png", max_report=12, *, points=()):
    with open(legend_path, encoding="utf-8") as f:
        legend = json.load(f)
    items = legend["items"] if isinstance(legend, dict) else legend
    allowed = {(i["r"], i["g"], i["b"]) for i in items}

    bad_colors = Counter()
    bad_by_zoom = Counter()
    semi_transparent = 0
    seen = Counter()
    n_tiles = 0

    for path, a in checked_images(tiles_dir, ext, points):
        n_tiles += 1
        alpha = a[..., 3]
        semi = np.count_nonzero((alpha != 0) & (alpha != 255))
        semi_transparent += int(semi)

        opaque = alpha == 255
        if not opaque.any():
            continue
        # 3列の行ソートを避け、RGBを1つの24ビット整数として数える。
        rgb = a[..., 0].astype(np.uint32)
        rgb = (rgb << 8) | a[..., 1]
        rgb = (rgb << 8) | a[..., 2]
        uniq, counts = np.unique(rgb[opaque], return_counts=True)
        for c, n in zip(uniq, counts):
            value = int(c)
            key = (value >> 16, (value >> 8) & 255, value & 255)
            seen[key] += int(n)
            if key not in allowed:
                bad_colors[key] += int(n)
                bad_by_zoom[zoom_of(path, tiles_dir)] += int(n)

    print(f"検証対象: {n_tiles} タイル ({tiles_dir})")
    print(f"凡例の色数: {len(allowed)} / 実際に現れた色数: {len(seen)}")
    for c, n in sorted(seen.items(), key=lambda kv: -kv[1]):
        mark = "OK " if c in allowed else "NG "
        title = next((i["title"] for i in items if (i["r"], i["g"], i["b"]) == c), "—")
        print(f"  {mark} rgb{c} {n:>10,} px  {title}")

    ok = bool(seen)
    if not ok:
        print("NG: タイルが0枚または全画素が透明。属性・凡例・格子を確認してください")
    if bad_colors:
        ok = False
        print(f"\nNG: 凡例に無い色が {len(bad_colors)} 種類 / "
              f"{sum(bad_colors.values()):,} px 出現した")
        print(f"    ZL別: {dict(sorted(bad_by_zoom.items()))}")
        for c, n in sorted(bad_colors.items(), key=lambda kv: -kv[1])[:max_report]:
            print(f"      rgb{c}  {n:,} px")
        print("    縮小方法が near 以外になっていないか確認すること")
    if semi_transparent:
        ok = False
        print(f"\nNG: 半透明ピクセルが {semi_transparent:,} px ある"
              "（仕様は不透明度 0 か最大値のみを推奨）")

    print("\n判定:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


@report_errors
def validate_numeric(tiles_dir, tilejson_path, ext="png", *, points=()):
    with open(tilejson_path, encoding="utf-8") as f:
        tj = json.load(f)
    num = tj["datapng"]["numeric"]
    f_, o_ = float(num["factor"]), float(num["offset"])
    vmin_exp = num.get("value_min")
    vmax_exp = num.get("value_max")

    n_tiles = 0
    semi_transparent = 0
    vmin = vmax = None
    out_of_range = 0

    for _, a in checked_images(tiles_dir, ext, points, tj):
        n_tiles += 1
        a = a.astype(np.int64)
        alpha = a[..., 3]
        semi_transparent += int(np.count_nonzero((alpha != 0) & (alpha != 255)))
        valid = alpha == 255
        if not valid.any():
            continue
        r, g, b = a[..., 0], a[..., 1], a[..., 2]
        rp = np.where(r < 2 ** 7, r, r - 2 ** 8)  # 仕様: r' = r or r - 2^8
        v = f_ * (2 ** 16 * rp + 2 ** 8 * g + b) + o_
        vv = v[valid]
        lo, hi = float(vv.min()), float(vv.max())
        vmin = lo if vmin is None else min(vmin, lo)
        vmax = hi if vmax is None else max(vmax, hi)
        if vmin_exp is not None:
            tol = abs(f_)
            out_of_range += int(np.count_nonzero(
                (vv < vmin_exp - tol) | (vv > vmax_exp + tol)))

    print(f"検証対象: {n_tiles} タイル ({tiles_dir})")
    print(f"係数 f={f_} / オフセット o={o_}")
    print(f"復号した値域: {vmin} 〜 {vmax}")
    if vmin_exp is not None:
        print(f"元ラスターの値域: {vmin_exp} 〜 {vmax_exp}")

    ok = vmin is not None
    if not ok:
        print("NG: タイルが0枚または全画素が透明。属性・欠損値・格子を確認してください")
    if out_of_range:
        ok = False
        print(f"\nNG: 元ラスターの値域から外れた画素が {out_of_range:,} px ある"
              "（縮小方法が near 以外になっていないか確認すること）")
    if semi_transparent:
        ok = False
        print(f"\nNG: 半透明ピクセルが {semi_transparent:,} px ある")

    print("\n判定:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


@report_errors
def main(argv=None):
    ap = argparse.ArgumentParser(description="生成タイルの仕様適合検証")
    ap.add_argument("tiles_dir")
    ap.add_argument("--ext", default="png")
    ap.add_argument("--point", type=float, nargs=2, action="append", default=[], metavar=("LON", "LAT"),
                    help="最大ズームで値が必要な既知の地点。複数指定可")
    a = ap.parse_args(argv)

    legend = os.path.join(a.tiles_dir, "legend.json")
    tilejson = os.path.join(a.tiles_dir, "tiles.json")
    with open(tilejson, encoding="utf-8") as f:
        kind = json.load(f)["datapng"]["tile_type"]
    if kind == "palette":
        return validate_palette(a.tiles_dir, legend, a.ext, points=a.point)
    if kind == "numeric":
        return validate_numeric(a.tiles_dir, tilejson, a.ext, points=a.point)
    raise ValueError(f"不明なタイル形式です。{kind}")


if __name__ == "__main__":
    sys.exit(main())
