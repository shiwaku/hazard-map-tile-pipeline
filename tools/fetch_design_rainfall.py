"""国交省の平成27年7月版 PDF から、別添表 1〜15 を読み直す。再生成時のみ pdfplumber が必要。"""

import argparse
import csv
import re
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen

from design_rainfall import (
    COLUMNS,
    CSV_PATH,
    HOURS,
    REGIONS,
    SOURCE,
    curves,
    region_label,
)


def extract(pdf):
    import pdfplumber

    rows = []
    with pdfplumber.open(pdf) as doc:
        for no, name in enumerate(REGIONS, 1):
            page = doc.pages[16 + 2 * (no - 1)]
            title = re.sub(r"\s+", "", page.extract_text().splitlines()[0])
            if not title.endswith(f"表-{no}地域ごとの最大降雨量（{region_label(no)}）"):
                raise ValueError(f"別添表の見出しを確認できない: {title}")
            # 1ページに上段・下段各4表。北陸では罫線の影響で空列も抽出される。
            for hours, table in zip(HOURS, page.extract_tables(), strict=True):
                header, fields, *data = [[s.strip() for s in row if s and s.strip()] for row in table]
                if header != [f"{hours}時間"] or fields != ["面積", "雨量"]:
                    raise ValueError(f"列の不一致: {title} {header} {fields}")
                for area, mm in data:
                    rows.append((no, name, hours, int(area.replace(",", "")), int(mm.replace(",", ""))))
    curves(rows)  # 不完全な抽出結果では既存ファイルを更新しない
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, help="省略時は国交省からPDFを取得")
    parser.add_argument("-o", "--output", type=Path, default=CSV_PATH)
    args = parser.parse_args()
    if args.pdf:
        pdf = args.pdf
    else:
        with urlopen(SOURCE, timeout=90) as response:
            pdf = BytesIO(response.read())
    rows = extract(pdf)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("w", encoding="utf-8", newline="") as dst:
        writer = csv.writer(dst, lineterminator="\n")
        writer.writerow(COLUMNS)
        writer.writerows(rows)
    print(f"{args.output} に{len(rows):,}行を保存しました")


if __name__ == "__main__":
    main()
