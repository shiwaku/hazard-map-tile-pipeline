"""想定最大規模の地域別降雨表と、各公表図に明記された前提降雨の照合。"""

import csv
import math
import re
import unicodedata
from itertools import pairwise
from pathlib import Path
from urllib.parse import urlsplit

SOURCE = "https://www.mlit.go.jp/river/shishin_guideline/pdf/shinsuisoutei_honnbun_1507.pdf"
CSV_PATH = Path(__file__).resolve().parents[1] / "data/reference/design_rainfall.csv"
COLUMNS = ("region_no", "region", "duration_hr", "area_km2", "rainfall_mm")
REGIONS = (
    "北海道北部", "北海道南部", "東北西部", "東北東部", "関東", "北陸", "中部", "近畿",
    "紀伊南部", "山陰", "瀬戸内", "中国西部", "四国南部", "九州北西部", "九州南東部",
)
HOURS = (1, 2, 3, 6, 12, 24, 48, 72)
# 平成27年7月版。各時間の面積区分数。丸めで同じ雨量が続く行も残す。
ROW_COUNTS = (19, 19, 19, 19, 19, 19, 19, 18, 16, 18, 19, 16, 17, 19, 17)


def region_label(number):
    return chr(0x2460 + number - 1) + REGIONS[number - 1]


def curves(rows):
    """表ごとに面積の厳密な増加と雨量の非増加を確認する。"""
    table = {region_label(no): {h: [] for h in HOURS} for no in range(1, 16)}
    for no, name, hours, area, mm in rows:
        if not 1 <= no <= len(REGIONS) or name != REGIONS[no - 1] or hours not in HOURS:
            raise ValueError(f"降雨表の地域・時間が不正: {no}, {name}, {hours}")
        points = table[region_label(no)][hours]
        if (mm <= 0 or (not points and area != 1) or
                (points and (area <= points[-1][0] or mm > points[-1][1]))):
            raise ValueError(f"降雨表の面積順・雨量が不正: {name} {hours}時間 {area}km² {mm}mm")
        points.append((area, mm))
    for region, count in zip(table, ROW_COUNTS, strict=True):
        for hours, points in table[region].items():
            if len(points) != count:
                raise ValueError(f"降雨表の行数が不正: {region} {hours}時間 {len(points)}行")
    return table


def load_table(path=CSV_PATH):
    with path.open(encoding="utf-8", newline="") as src:
        reader = csv.reader(src)
        if tuple(next(reader, ())) != COLUMNS:
            raise ValueError(f"降雨表の見出しが不正: {path}")
        return curves((int(no), name, int(h), int(area), int(mm))
                      for no, name, h, area, mm in reader)


def interpolate(points, x):
    """最小値未満は先頭の値。最大値を超える側に外挿しない。"""
    if x <= points[0][0]:
        return points[0][1]
    for (a, v), (b, w) in pairwise(points):
        if x <= b:
            if x == b:
                return w
            if v is None or w is None:
                return None
            return v + (w - v) * ((x - a) / (b - a))
    return None


def reference_mm(region_table, hours, area):
    # 各時間で面積の刻みが異なる。各列の面積方向を先に補間する。
    return interpolate([(h, interpolate(region_table[h], area)) for h in HOURS], hours)


def positive(key, value):
    try:
        n = float(value)
        if math.isfinite(n) and n > 0:
            return n
    except (ValueError, TypeError):
        pass
    raise ValueError(f"FORCING_{key} には正の有限値が必要")


def check_scenarios(scenario, forcing_scenario):
    """明示された降雨規模だけを比較する。地域名などの自由記述から規模を推測しない。"""
    def scale(label):
        if not isinstance(label, str):
            raise TypeError("SCENARIO と FORCING_SCENARIO は文字列で指定してください")
        text = "".join(unicodedata.normalize("NFKC", label).split())
        planned = "計画規模" in text or "計画降雨" in text
        maximum = bool(re.search(r"想定(?:し[得う]る)?最大(?:規模|降雨|$|\()", text))
        if planned != maximum:
            return "計画規模" if planned else "想定最大規模"
        return None

    left, right = scale(scenario), scale(forcing_scenario)
    if left and right and left != right:
        raise ValueError(f"想定規模が矛盾しています。SCENARIO={scenario!r}、FORCING_SCENARIO={forcing_scenario!r}。"
                         "原典と公表図を照合し、設定ファイルの該当する想定規模を修正してください")


def check_forcing(scenario, region, duration, area, rainfall, source, one_hour=""):
    """未設定の既存データはそのまま。比較結果は採用値に混ぜない。"""
    if not any((scenario, region, duration, area, rainfall, source, one_hour)):
        return None, []
    if not scenario.strip() or not region or not area:
        raise ValueError("前提降雨には FORCING_SCENARIO、FORCING_REGION、FORCING_AREA_KM2 "
                         "（対象面積が公表図にない場合は unknown）が必要")
    url = urlsplit(source)
    if url.scheme not in ("http", "https") or not url.hostname or any(c.isspace() for c in source):
        raise ValueError("FORCING_SOURCE に採用値が記載された公表資料のURLが必要")
    table = load_table()
    if region in REGIONS:
        region = region_label(REGIONS.index(region) + 1)
    if region not in table:
        raise ValueError(f"FORCING_REGION が不明: {region}。候補: {', '.join(table)}")
    hours = positive("DURATION_HR", duration)
    km2 = None if area == "unknown" else positive("AREA_KM2", area)
    mm = positive("RAINFALL_MM", rainfall)
    forcing = {
        "scenario": scenario.strip(), "region": region, "duration_hr": hours,
        "area_km2": km2, "rainfall_mm": mm, "source": source,
    }
    samples = [(hours, mm)]
    if one_hour:
        if hours == 1:
            raise ValueError("1時間雨量が重複。FORCING_RAINFALL_1H_MM は省略すること")
        forcing["rainfall_1h_mm"] = positive("RAINFALL_1H_MM", one_hour)
        samples.append((1, forcing["rainfall_1h_mm"]))

    warnings = []
    for h, value in samples:
        # 面積不明なら全区分を通じた上限との比較だけ可能。面積の補完はしない。
        limit = reference_mm(table[region], h, km2 if km2 is not None else 1)
        label = f"{region} {h:g}時間"
        if limit is None:
            warnings.append(f"{label} は降雨表の範囲外のため比較できません")
        elif value > limit and not math.isclose(value, limit, rel_tol=1e-12):
            scope = "面積不明、全区分の上限" if km2 is None else f"{km2:g} km²での上限"
            warnings.append(f"{label} の公表値 {value:g} mm は地域別降雨表の値 "
                            f"{limit:g} mm（{scope}）を上回ります。公表値を保持します")
    return forcing, warnings
