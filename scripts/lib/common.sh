#!/usr/bin/env bash
# 共通処理: 設定ロード・既定値・ログ・依存チェック
# 各ステップスクリプトの先頭で source して使う.

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
TOOLS_DIR="$REPO_ROOT/tools"
COLORS_DIR="$REPO_ROOT/colors"

# ---- ログ -------------------------------------------------------------------

log()  { printf '\033[1;34m[%s]\033[0m %s\n' "${STEP_NAME:-pipeline}" "$*" >&2; }
warn() { printf '\033[1;33m[%s] 警告:\033[0m %s\n' "${STEP_NAME:-pipeline}" "$*" >&2; }
die()  { printf '\033[1;31m[%s] エラー:\033[0m %s\n' "${STEP_NAME:-pipeline}" "$*" >&2; exit 1; }

run() { log "実行: $*"; "$@"; }

# ---- 設定 -------------------------------------------------------------------

load_config() {
  local conf="${1:-}"
  [[ -n "$conf" ]] || die "設定ファイルを第1引数に指定すること (例: config/sample.conf)"
  [[ -f "$conf" ]] || die "設定ファイルが無い: $conf"

  # --- 既定値 ---------------------------------------------------------------
  DATASET_ID=""                 # 出力ディレクトリ名。必須
  DATASET_NAME=""               # ビューワの表示名。省略時は DATASET_ID
  SRC_DIR=""                    # 入力ディレクトリ。必須
  SRC_PATTERN=""                # ファイル名の部分一致で絞り込む（省略可）
  MLIT_FILE=""                  # 電子化ガイドラインの原典。SRC_DIR からの相対パス
  SRC_SRS="auto"                # 入力の CRS。auto なら埋め込みから判定
  RASTER_GRID="auto"            # auto はメートル投影格子を保持。geographic は従来の経緯度格子
  VALUE_FIELD="auto"            # 区分コードまたは量が入っている属性名
  VALUE_KIND="auto"             # rank | category | depth (quantity) | auto
  HAZARD_TYPE=""
  INDICATOR_NAME=""
  UNIT_STATUS=""
  TIME_REFERENCE=""
  DATA_VERSION=""
  INDICATOR_SOURCE=""
  SCENARIO=""
  TILE_TYPE="auto"              # palette | numeric | auto
  RANK_DEF=""                   # colors/*.json（palette のとき必須）
  MESH_SIZE="auto"              # メッシュ1辺のメートル数。auto なら頂点間隔から実測
  UPSCALE=2                     # ラスタライズ後の拡大倍率（最近傍法）
  MIN_ZOOM=9
  MAX_ZOOM="auto"
  MAX_ZOOM_MARGIN=3             # ネイティブZLへの加算段数
  MAX_ZOOM_CAP=18
  TILE_RESAMPLING="near"        # 最大ZLと下位ZLの両方で最近傍法を使う
  TILE_FORMAT="png"
  NUM_FACTOR="auto"             # 一般入力は0.01、標準メッシュは指標の精度に合わせる
  NUM_OFFSET=0                  # 数値PNGのオフセット o
  NUM_UNIT="auto"
  SRC_ENCODING="auto"           # 入力 DBF の文字コード。auto なら指定の無いものを CP932 と仮定
  MAKEVALID="true"              # ogr2ogr -makevalid を使うか
  PROCESSES=8
  TILE_URL=""                   # tiles.json に書く URL テンプレート
  ATTRIBUTION=""
  DESCRIPTION=""
  FORCING_SCENARIO=""
  FORCING_REGION=""
  FORCING_DURATION_HR=""
  FORCING_AREA_KM2=""
  FORCING_RAINFALL_MM=""
  FORCING_RAINFALL_1H_MM=""
  FORCING_SOURCE=""
  RESUME="false"

  # shellcheck disable=SC1090
  source "$conf"

  CONFIG_FILE="$conf"
  [[ -n "$DATASET_ID" ]] || die "DATASET_ID が未設定: $conf"
  [[ -n "$SRC_DIR" ]]    || die "SRC_DIR が未設定: $conf"

  # 相対パスは設定ファイルからではなくリポジトリルートから解決する
  [[ "$SRC_DIR" = /* ]] || SRC_DIR="$REPO_ROOT/$SRC_DIR"
  if [[ -n "$RANK_DEF" && "$RANK_DEF" != /* ]]; then RANK_DEF="$REPO_ROOT/$RANK_DEF"; fi

  OUT_DIR="$REPO_ROOT/output/$DATASET_ID"
  INSPECT_DIR="$OUT_DIR/inspect"
  WORK_DIR="$OUT_DIR/work"
  TILES_DIR="$OUT_DIR/tiles"
  INPUTS_JSON="$INSPECT_DIR/inputs.json"

  if [[ -z "$MLIT_FILE" ]]; then
    [[ "$NUM_FACTOR" != auto ]] || NUM_FACTOR=0.01
    [[ "$NUM_UNIT" != auto ]] || NUM_UNIT=m
  fi
  # 標準入力では解析した指標と単位を再利用する。設定の切替時に別の中間ファイルを使わない。
  if [[ "${STEP_NAME:-}" =~ ^0[2-5]_ && ( -n "$MLIT_FILE" || -f "$INSPECT_DIR/mlit.gpkg" ) ]]; then
    local resolved
    resolved="$(python3 - "$INPUTS_JSON" "$SRC_DIR" "$MLIT_FILE" "$HAZARD_TYPE" "$VALUE_FIELD" <<'PY'
import json, sys
from pathlib import Path

manifest, source, filename, hazard, field = sys.argv[1:]
result = json.loads(Path(manifest).read_text(encoding="utf-8"))
info, d = result.get("mlit", {}), result["decisions"]
if info.get("source", "") != filename or (filename and (
        info["hazard"] != hazard or Path(result["src_dir"]).resolve() != Path(source).resolve() or
        info["requested_field"] != field)):
    raise SystemExit("原典または指標が入力検査時と異なります")
if filename:
    print(d["num_factor"], d["num_offset"], d["num_unit"], sep="|")
PY
)" || die "標準入力の検査結果を確認できません。Step 1 から実行してください"
    if [[ -n "$MLIT_FILE" ]]; then
      IFS='|' read -r NUM_FACTOR NUM_OFFSET NUM_UNIT <<< "$resolved"
    fi
  fi

  [[ -n "$TILE_URL" ]] || TILE_URL="./{z}/{x}/{y}.${TILE_FORMAT}"

  mkdir -p "$OUT_DIR"
}

# inputs.json から判定結果を読む。各ステップはここだけを根拠にする。
decision() {
  local key="$1"
  [[ -f "$INPUTS_JSON" ]] || die "$INPUTS_JSON が無い。先に 01_inspect.sh を実行すること"
  python3 - "$INPUTS_JSON" "$key" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as src:
    v = json.load(src)["decisions"].get(sys.argv[2])
if isinstance(v, list):
    print(*v)
else:
    print("" if v is None else v)
PY
}

# ---- 依存チェック -----------------------------------------------------------

require_cmd() {
  for c in "$@"; do
    command -v "$c" >/dev/null 2>&1 || die "$c が見つからない。GDAL をインストールすること"
  done
}

require_python_gdal() {
  python3 -c "from osgeo import gdal" 2>/dev/null \
    || die "Python の GDAL バインディング (osgeo) が無い"
}

# ---- 入力の文字コード -------------------------------------------------------

# シェープファイルの DBF の文字コードは、.cpg ファイルか DBF ヘッダの LDID
# （29 バイト目）で示される。国土数値情報は LDID=19（Shift-JIS）が入っているので
# GDAL が正しく読む。一方、電子化ガイドラインの MAXALL シェープは LDID=0（指定なし）で
# .cpg も無く、GDAL は日本語のフィールド名を生バイトのまま返す。属性名が
# `浸水深` ではなく `\udc90Z...` になり、VALUE_FIELD の指定が一致しなくなる
# （石川県の公開データで実際に踏んだ）。
#
# 指定がまったく無いときだけ CP932 を仮定する。日本語のハザードデータでは
# 事実上これで正しく、指定があるデータには触らないので既存の入力を壊さない。
resolve_src_encoding() {
  local mode="${SRC_ENCODING:-auto}"
  if [[ "$mode" != "auto" ]]; then
    [[ -n "$mode" ]] && { export SHAPE_ENCODING="$mode"; log "SHAPE_ENCODING=$mode（設定で明示指定）"; }
    return 0
  fi

  local enc
  enc="$(list_inputs "$SRC_DIR" "$SRC_PATTERN" | python3 -c '
import os, sys

for raw in sys.stdin.buffer.read().split(b"\0"):
    if not raw:
        continue
    path = os.fsdecode(raw)
    stem, ext = os.path.splitext(path)
    if ext.lower() != ".shp":
        continue
    # .cpg があれば GDAL がそれを見るので触らない
    if any(os.path.exists(stem + e) for e in (".cpg", ".CPG")):
        break
    dbf = next((stem + e for e in (".dbf", ".DBF") if os.path.exists(stem + e)), None)
    if not dbf:
        break
    with open(dbf, "rb") as f:
        f.seek(29)
        ldid = f.read(1)
    if ldid and ldid[0] == 0:
        print("CP932")
    break
')" || return 0

  if [[ "$enc" == "CP932" ]]; then
    export SHAPE_ENCODING="CP932"
    log "DBF に文字コードの指定が無いため SHAPE_ENCODING=CP932 を仮定する"
  fi
}

# 入力ファイルを NUL 区切りで列挙する（空白・日本語のファイル名に耐える）
list_inputs() {
  local dir="$1" pattern="${2:-}"
  if [[ -n "$pattern" ]]; then
    find "$dir" -type f \( -iname '*.shp' -o -iname '*.geojson' -o -iname '*.json' \
      -o -iname '*.gpkg' -o -iname '*.fgb' \) -name "*${pattern}*" -print0 | sort -z
  else
    find "$dir" -type f \( -iname '*.shp' -o -iname '*.geojson' -o -iname '*.json' \
      -o -iname '*.gpkg' -o -iname '*.fgb' \) -print0 | sort -z
  fi
}
