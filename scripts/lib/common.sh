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
  # 標準入力の auto 値を置き換える前に、Step 1 と同じ検査条件を保存する。
  if [[ "${STEP_NAME:-}" =~ ^0[1-5]_ ]]; then
    inspection_args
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

inspection_args() {
  local encoding="$SRC_ENCODING"
  if [[ -z "$MLIT_FILE" && "$encoding" == auto && -n "${SHAPE_ENCODING:-}" ]]; then
    encoding="$SHAPE_ENCODING"
  fi
  INSPECT_ARGS=(
    "$SRC_DIR"
    --dataset-id "$DATASET_ID"
    --src-encoding "$encoding"
    --value-field "$VALUE_FIELD"
    --value-kind "$VALUE_KIND"
    --tile-type "$TILE_TYPE"
    --rankdef "$RANK_DEF"
    --offset "$NUM_OFFSET"
    --indicator "$HAZARD_TYPE" "$INDICATOR_NAME" "$UNIT_STATUS" "$TIME_REFERENCE"
                "$DATA_VERSION" "$INDICATOR_SOURCE" "$SCENARIO"
    --upscale "$UPSCALE" --resampling "$TILE_RESAMPLING"
    --min-zoom "$MIN_ZOOM"
    --max-zoom "$MAX_ZOOM"
    --max-zoom-margin "$MAX_ZOOM_MARGIN"
    --max-zoom-cap "$MAX_ZOOM_CAP"
    --mesh-size "$MESH_SIZE"
    --srs "$SRC_SRS"
    --raster-grid "$RASTER_GRID"
    --forcing "$FORCING_SCENARIO" "$FORCING_REGION" "$FORCING_DURATION_HR" "$FORCING_AREA_KM2"
              "$FORCING_RAINFALL_MM" "$FORCING_SOURCE" "$FORCING_RAINFALL_1H_MM"
    -o "$INSPECT_DIR"
  )
  [[ -n "$SRC_PATTERN" ]] && INSPECT_ARGS+=(--pattern "$SRC_PATTERN")
  [[ "$NUM_FACTOR" != auto ]] && INSPECT_ARGS+=(--factor "$NUM_FACTOR")
  [[ "$NUM_UNIT" != auto ]] && INSPECT_ARGS+=(--unit "$NUM_UNIT")
  [[ -n "$MLIT_FILE" ]] && INSPECT_ARGS+=(--mlit-file "$MLIT_FILE")
  return 0
}

pipeline_state() {
  python3 "$TOOLS_DIR/pipeline_state.py" "$1" "$2" "$MAKEVALID" "$TILE_FORMAT" "$RESUME" "${INSPECT_ARGS[@]}"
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
