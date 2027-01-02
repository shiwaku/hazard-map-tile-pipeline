"""入力値の全件検査。属性の自動推定に使う標本と、変換の可否を決める検査を分ける。"""

import math
from collections import Counter
from struct import pack, unpack
from urllib.parse import urlsplit

from design_rainfall import check_scenarios
from mlit_tables import ORIGINS, check_labels, field_unit, time_reference


def indicator_metadata(hazard, name, basis, time_reference, edition, source, scenario,
                       *, representation, unit):
    if representation != "category" and not any((hazard, name, basis, time_reference, edition, source, scenario)):
        return None
    if not hazard or not name:
        raise ValueError("HAZARD_TYPE と INDICATOR_NAME を両方指定してください")
    if source and (urlsplit(source).scheme not in ("http", "https") or not urlsplit(source).hostname
                   or any(c.isspace() for c in source)):
        raise ValueError("INDICATOR_SOURCE は公表資料のURLで指定してください")
    if basis not in ("", "documented", "inferred") or (basis and not unit):
        raise ValueError("UNIT_STATUS は単位がある場合に documented または inferred を指定してください")
    fields = {
        "hazard": hazard, "name": name, "representation": representation, "unit": unit,
        "unit_status": basis, "time_reference": time_reference, "edition": edition,
        "source": source, "scenario": scenario,
    }
    return {k: v for k, v in fields.items() if v}


def check_metadata(meta):
    """検査前に作成された TileJSON や外部の PMTiles も収録前に再確認する。"""
    info = meta.get("indicator") or {}
    forcing = meta.get("forcing") or {}
    if not isinstance(info, dict) or not isinstance(forcing, dict):
        raise TypeError("indicator と forcing はオブジェクトで指定してください")
    check_scenarios(info.get("scenario") or "", forcing.get("scenario") or "")
    mlit = meta.get("mlit")
    if mlit is None:
        return
    field = mlit.get("field") if isinstance(mlit, dict) else None
    if not isinstance(field, str) or not field:
        raise ValueError("標準入力の選択列 mlit.field がありません")
    actual = meta["datapng"].get("value_field")
    if field != actual:
        raise ValueError(f"標準入力の選択列 {field!r} と datapng.value_field={actual!r} が一致しません")
    hazard, name = info.get("hazard"), info.get("name")
    if hazard not in ORIGINS or not isinstance(name, str) or not name:
        raise ValueError(f"標準入力の選択列 {field!r} に水害と指標が必要です")
    reference = info.get("time_reference") or ""
    if time_reference(hazard, field) and not reference:
        raise ValueError(f"標準入力の選択列 {field!r} に時間の基準がありません")
    check_labels(hazard, field, name, reference)
    unit = info.get("unit", "")
    if unit != field_unit(field):
        raise ValueError(f"標準入力の選択列 {field!r} の単位は {field_unit(field)!r} です。指定値 {unit!r}")


class ValueAudit:
    """値と件数をブロック単位で受け取る。大量の異なる数値を全件メモリに保持しない。"""

    def __init__(self, kind, tile_type, legend, factor, offset):
        self.coded = kind == "rank"
        self.numeric = tile_type == "numeric" or (tile_type == "auto" and not self.coded)
        self.legend = legend
        self.factor, self.offset = factor, offset
        if self.numeric:
            if self.coded:
                raise ValueError("区分コードから数値PNGは作れません。TILE_TYPE=palette を指定してください")
            if not math.isfinite(factor) or factor <= 0 or not math.isfinite(offset):
                raise ValueError("NUM_FACTOR は正の有限値、NUM_OFFSET は有限値が必要です")
        elif legend is None:
            raise ValueError("パレットPNGには RANK_DEF が必要です。colors/ の凡例を指定してください")
        self.codes = {r["rank"] for r in legend.ranks} if legend else set()
        self.histogram = Counter()
        self.valid = self.nulls = self.nodata = self.invalid = 0
        self.examples = Counter()
        self.minimum = self.maximum = None
        self.to_zero = self.crossings = 0

    def _invalid(self, value, count):
        self.invalid += count
        if value in self.examples or len(self.examples) < 12:
            self.examples[value] += count

    def add(self, counts):
        for value, count in counts.items():
            if value is None:
                self.nulls += count
                continue
            if not math.isfinite(value):
                self._invalid(value, count)
                continue
            if self.coded:
                if value == self.legend.nodata_rank:
                    self.nodata += count
                    continue
                if value not in self.codes:
                    self._invalid(value, count)
                    continue
                self.histogram[int(value)] += count
            elif self.numeric:
                if isinstance(value, int) and float(value) != value:
                    raise ValueError(f"結合先の実数型で正確に表せない整数です。{value}")
                # Step 3 の Float32 と Step 4 の最近接偶数丸めを再現する。
                if abs(value) > 3.4028234663852886e38:
                    self._invalid(value, count)
                    continue
                raw = unpack("f", pack("f", value))[0]
                encoded = (raw - self.offset) / self.factor
                if (raw == -9999 or not math.isfinite(encoded)
                        or not -(2**23) <= round(encoded) < 2**23):
                    self._invalid(value, count)
                    continue
                restored = self.factor * round(encoded) + self.offset
                if value > 0 and restored == 0:
                    self.to_zero += count
                if self.legend and self.legend.classify(value) != self.legend.classify(restored):
                    self.crossings += count
            elif self.legend.classify(value) is None:
                self._invalid(value, count)
                continue
            self.valid += count
            self.minimum = value if self.minimum is None else min(value, self.minimum)
            self.maximum = value if self.maximum is None else max(value, self.maximum)

    def finish(self):
        if self.invalid:
            reason = ("凡例に未定義のコード。RANK_DEF を確認" if self.coded else
                      "数値PNGの範囲外または予約値 -9999。係数・オフセット・入力値を確認"
                      if self.numeric else "凡例の範囲外。上下限と単位を確認")
            raise ValueError(f"{reason}。計 {self.invalid:,} 件、例 {dict(self.examples)}")
        if not self.valid:
            raise ValueError(f"有効な値がありません。NULL {self.nulls:,} 件、透明コード {self.nodata:,} 件")
        result = {"valid": self.valid, "null": self.nulls, "nodata": self.nodata,
                  "minimum": self.minimum, "maximum": self.maximum}
        if self.numeric:
            result["positive_to_zero"] = self.to_zero
            if self.legend:
                result["rank_changes"] = self.crossings
        if self.coded:
            result["codes"] = dict(sorted(self.histogram.items()))
        return result
