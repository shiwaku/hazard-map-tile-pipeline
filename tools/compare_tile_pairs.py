"""同じ量を表す数値PNGとパレットPNGの透明範囲と区分を全ズームで比較する。"""

import argparse
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
from rankdef import RankDef
from validate_tiles import load_rgba


def compare(numeric, palette):
    a, b = [json.loads((folder / "tiles.json").read_text(encoding="utf-8"))
            for folder in (numeric, palette)]
    if a["datapng"]["tile_type"] != "numeric" or b["datapng"]["tile_type"] != "palette":
        raise ValueError("数値PNG、パレットPNGの順に tiles/ を指定してください")
    for key in ("bounds", "minzoom", "maxzoom", "scheme"):
        if a[key] != b[key]:
            raise ValueError(f"比較範囲が異なります: {key}")
    if a.get("indicator") and b.get("indicator"):
        for key in ("hazard", "name", "scenario", "time_reference"):
            if a["indicator"].get(key) != b["indicator"].get(key):
                raise ValueError(f"比較する指標の定義が異なります: {key}")
    num = a["datapng"]["numeric"]
    doc = json.loads((palette / "legend.json").read_text(encoding="utf-8"))
    if num["unit"] != doc.get("unit", ""):
        raise ValueError("数値と凡例の単位が異なります")
    legend = RankDef({"id": "check", "ranks": [
        dict(item, rgb=[item["r"], item["g"], item["b"]]) for item in doc["items"]
    ], "nodata_rank": doc.get("nodata_rank", 0)})
    if not legend.intervals or len(legend.intervals) != len(legend.ranks):
        raise ValueError("比較には全区分の上下限が必要です")
    intervals = sorted(legend.intervals)
    lows = np.asarray([lo for lo, _, _ in intervals])
    highs = np.asarray([hi for _, hi, _ in intervals])
    rgb = {item["rank"]: item["rgb"] for item in legend.ranks}
    colors = np.asarray([rgb[code] for _, _, code in intervals])
    stats = defaultdict(Counter)
    keys = {p.relative_to(folder) for folder in (numeric, palette) for p in folder.glob("*/*/*.png")}
    if not keys:
        raise ValueError("比較するタイルがありません")
    blank = np.zeros((256, 256, 4), dtype=np.uint8)
    for key in sorted(keys):
        z = int(key.parts[0])
        left, right = [load_rgba(folder / key) if (folder / key).exists() else blank
                       for folder in (numeric, palette)]
        visible = left[:, :, 3] == 255
        same_alpha = left[:, :, 3] == right[:, :, 3]
        mask = same_alpha & visible
        r, g, blue = left[mask, :3].astype(np.int32).T
        raw = (np.where(r < 128, r, r - 256) << 16) + (g << 8) + blue
        values = raw * num["factor"] + num["offset"]
        idx = np.searchsorted(lows, values, side="right") - 1
        match = ((idx >= 0) & (values < highs[idx]) &
                 np.all(colors[idx] == right[mask, :3], axis=1))
        stats[z].update(tiles=1, pixels=int(mask.sum()), alpha=int((~same_alpha).sum()),
                        rank=int((~match).sum()))
    if not any(item["pixels"] for item in stats.values()):
        raise ValueError("両形式に共通する有効画素がありません")
    return dict(sorted(stats.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("numeric", type=Path)
    parser.add_argument("palette", type=Path)
    parser.add_argument("--strict", action="store_true", help="丸めによる区分差もエラーにする")
    args = parser.parse_args()
    stats = compare(args.numeric, args.palette)
    totals = Counter()
    for z, counts in stats.items():
        totals.update(counts)
        print(f"ZL{z}　{counts['tiles']:,}枚　共通 {counts['pixels']:,} px　"
              f"透明度差 {counts['alpha']:,} px　区分差 {counts['rank']:,} px")
    print(f"合計　共通 {totals['pixels']:,} px　透明度差 {totals['alpha']:,} px　"
          f"区分差 {totals['rank']:,} px")
    if totals["alpha"] or (args.strict and totals["rank"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
