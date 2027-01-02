"""国交省「浸水想定区域図データ電子化ガイドライン」第5.1版のメッシュ表。

ファイル種別・水害・指標を先に確定し、数値列のヒューリスティックは使用しない。
"""
import csv
import math
import re
import unicodedata
from dataclasses import dataclass

from mlit_mesh import check_corners

ORIGINS = {"洪水": "破堤", "内水": "溢水開始", "高潮": "破堤", "津波": "水面変動発生"}
DURATION = "0.5m浸水継続時間"
DRAIN = ("0.5m排水時間", "0.3m排水時間", "0.05m排水時間", "0.01m排水時間")
DEPTH = ("地盤高", "浸水深", "流速")
TIME = ("浸水開始時間", "最大浸水深", "最大浸水深発生時間", *DRAIN, DURATION,
        "最大流速", "X方向最大流速", "Y方向最大流速")
RISK = ("浸水頻度",)
LEVEL = ("基準水位", "フルード数")
CORNERS = tuple(f"P{i}{axis}" for i in range(1, 5) for axis in ("経度", "緯度"))
RISK_LABELS = {"RISKMAP_ALL": "全浸水範囲", "RISKMAP_DEEPER0.5M": "浸水深0.5m以上",
               "RISKMAP_DEEPER3.0M": "浸水深3m以上"}


def header(text):
    key = "".join(unicodedata.normalize("NFKC", text).split()).lstrip("#")
    key = re.sub(r"^P([1-4])_", r"P\1", key)
    key = re.sub(r"^0\.([35])0m", r"0.\1m", key)
    return {"標高": "地盤高", "基準水位(m)": "基準水位"}.get(key, key)


@dataclass(frozen=True)
class Table:
    hazard: str
    columns: tuple[str, ...]
    role: str
    field: str
    envelope: bool

    @property
    def unit(self):
        return field_unit(self.field)

    @property
    def time_reference(self):
        return time_reference(self.hazard, self.field)


def field_unit(field):
    if field.endswith("時間"):
        return "分"
    if field.endswith("流速"):
        return "m/s"
    return "" if field in RISK else "m"


def time_reference(hazard, field):
    if field == DURATION:
        return "浸水深0.5m以上の継続時間"
    return f"{ORIGINS[hazard]}から" if field.endswith("時間") else ""


def check_labels(hazard, field, name, reference):
    """標準列に別の指標や起点を上書きさせない。表記上の差は header と同じ規則で扱う。"""
    origin = time_reference(hazard, field)
    labels = {field}
    if field == DURATION:
        labels.update(("浸水継続時間", origin))
    label = header(name)
    # 括弧内に別の指標や起点があると、本体だけの照合では取り違えを見落とす。
    if match := re.fullmatch(r"([^()]+)\(([^()]+)\)", label):
        base, note = match.groups()
        if (re.fullmatch(r"(?:ケース|CASE|BP)[0-9]+", note, re.IGNORECASE)
                or note == "最大包絡" or note == field_unit(field)
                or note.replace("時から", "から") == origin
                or (field == DURATION and note in ("0.5m以上", "浸水深0.5m以上"))):
            label = base
    problems = []
    if name and label not in labels:
        problems.append(f"INDICATOR_NAME={name!r}（標準の指標 {field!r}）")
    if origin and reference and (not isinstance(reference, str) or header(reference).replace("時から", "から") != origin):
        problems.append(f"TIME_REFERENCE={reference!r}（標準の時間の基準 {origin!r}）")
    if problems:
        raise ValueError(f"{hazard} の選択列 VALUE_FIELD={field!r} と一致しません。"
                         + "、".join(problems) + "。該当する指定を省略するか、原典に合わせて修正してください")


def table_for(filename, hazard, requested="auto"):
    if hazard not in ORIGINS:
        raise ValueError("MLIT_FILE には HAZARD_TYPE を 洪水・内水・高潮・津波 のいずれかで指定してください")
    stem, _, ext = filename.upper().rpartition(".")
    if ext == "SHP":
        stem = re.sub(r"_(?:[0-9]{6}|[0-9]{8})$", "", stem)
    case = re.fullmatch(r"(BP[0-9]{5}|CASE[0-9]{3})_(MAX|[0-9]{5}M|TIME)", stem)
    envelope = stem in ("MAXALL", "MAXALL_TIME")
    if case and case[1].startswith("BP") != (hazard == "洪水"):
        raise ValueError(f"{hazard}のファイル名に一致しません: {filename}")
    if ext == "CSV" and stem in RISK_LABELS and hazard == "洪水":
        columns, role, choices = RISK, RISK_LABELS[stem], RISK
    elif ext == "CSV" and stem == "HIGHESTWL" and hazard == "津波":
        columns, role, choices = LEVEL, "基準水位（最大包絡）", ("基準水位",)
    elif ext in ("CSV", "SHP") and (stem == "MAXALL" or (case and case[2] != "TIME")):
        columns = DEPTH
        role = "浸水深（最大包絡）" if envelope else stem
        choices = ("浸水深",)
        if case and hazard != "津波":
            choices += ("流速",)
    elif ext == "CSV" and (stem == "MAXALL_TIME" or (case and case[2] == "TIME")):
        columns = TIME
        role = "解析メッシュ（最大包絡）" if envelope else stem
        if envelope:
            # 津波編26〜27では継続時間や到達時間の最大包絡ではない。
            choices = ("最大浸水深",) if hazard == "津波" else (DURATION, "最大流速", "最大浸水深")
        else:
            choices = TIME[:3] if hazard == "津波" else TIME
    else:
        raise ValueError(f"未対応の電子化ガイドラインのファイルまたは水害です: {hazard} / {filename}")
    field = choices[0] if requested == "auto" else header(requested)
    if field not in choices:
        raise ValueError(f"{filename} の VALUE_FIELD は {', '.join(choices)} から指定してください")
    return Table(hazard, columns, role, field, envelope)


def text_encoding(path, encoding):
    if encoding and encoding != "auto":
        return encoding
    with path.open("rb") as src:
        try:
            src.readline().decode("utf-8-sig")
            return "utf-8-sig"
        except UnicodeDecodeError:
            return "cp932"


def quantity(key, raw):
    try:
        number = float(raw)
    except (ValueError, TypeError, OverflowError):
        raise ValueError(f"{key} の数値が不正です: {raw!r}") from None
    signed = key in ("地盤高", "X方向最大流速", "Y方向最大流速")
    if not math.isfinite(number) or (number < 0 and not signed):
        raise ValueError(f"{key} の値が範囲外です: {raw!r}")
    if key.endswith("時間") and (not number.is_integer() or number > 99999):
        raise ValueError(f"{key} は5桁以内の整数（分）で指定してください: {raw!r}")
    if key == "浸水頻度" and number not in range(1, 8):
        raise ValueError(f"浸水頻度はコード1〜7です: {raw!r}")
    return number


def _read_value(row, table):
    values = {key: quantity(key, raw) if raw else None
              for key, raw in zip(table.columns, row, strict=True)}
    if table.columns == DEPTH:
        if values["地盤高"] is None or values["浸水深"] is None:
            raise ValueError("地盤高と浸水深は必須です")
        if (table.envelope or table.hazard == "津波") and values["流速"] is not None:
            raise ValueError("最大包絡の浸水深CSVおよび津波では流速欄を空欄にしてください")
    if table.columns == TIME:
        depth = values["最大浸水深"]
        if depth is None:
            raise ValueError("最大浸水深は必須です")
        if table.envelope:
            for key in ("浸水開始時間", "最大浸水深発生時間", *DRAIN, *TIME[-2:]):
                if values[key] is not None:
                    raise ValueError(f"MAXALL_TIME.CSV の {key} は空欄です")
        if table.hazard == "津波":
            if any(values[key] is not None for key in TIME[3:]):
                raise ValueError("津波では排水時間・継続時間・流速の欄は空欄です")
        elif (depth < 0.5) != (values[DURATION] is None):
            raise ValueError("0.5m浸水継続時間は最大浸水深0.5m未満で空欄、それ以外は整数（分）です")
    value = values[table.field]
    if value is None and table.field not in (*DRAIN, DURATION):
        raise ValueError(f"{table.field} が空欄です")
    return value


def csv_cells(path, table, encoding="auto"):
    """件数見出し、件数、列見出し、各メッシュの順で読み、対象行だけを保持する。"""
    keys = ("メッシュコード", *table.columns, *CORNERS)
    with path.open(encoding=text_encoding(path, encoding), newline="") as src:
        rows = csv.reader(src, strict=True)
        try:
            title = next(rows, [])
            allowed = ("危険区域等メッシュ数", "浸水メッシュ数") if table.columns == LEVEL else ("浸水メッシュ数",)
            if not title or header(title[0]) not in allowed or any(v.strip() for v in title[1:]):
                raise ValueError(f"件数の見出しは {allowed[0]} です")
            size = next(rows, [])
            if not size or not re.fullmatch("[0-9]+", size[0].strip()) or any(v.strip() for v in size[1:]):
                raise ValueError("メッシュ数が不正です")
            count = int(size[0])
            names = tuple(header(v) for v in next(rows, []))
            if names != keys:
                raise ValueError(f"列名または列順が不正です。必要な列: {','.join(keys)}")
            total = 0
            for row in rows:
                if len(row) != len(keys):
                    raise ValueError(f"{len(keys)}列が必要です（実際は{len(row)}列）")
                code = row[0].strip()
                value = _read_value([s.strip() for s in row[1:-8]], table)
                try:
                    coords = [float(x) for x in row[-8:]]
                except ValueError:
                    raise ValueError("四隅の経度・緯度が数値ではありません") from None
                cell = check_corners(code, list(zip(coords[::2], coords[1::2])))
                total += 1
                yield rows.line_num, code, cell, value
            if total != count:
                raise ValueError(f"宣言メッシュ数 {count} と実際の件数 {total} が一致しません")
        except (ValueError, csv.Error) as exc:
            raise ValueError(f"{path.name} {max(1, rows.line_num)}行目: {exc}") from exc
