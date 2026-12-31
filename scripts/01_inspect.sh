#!/usr/bin/env bash
# Step 1: 入力検査。auto 値を解決して inspect/{inputs.json,report.md} に残す。
# 以降のステップは inputs.json だけを読む。

STEP_NAME="01_inspect"
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"
load_config "${1:-}"
require_python_gdal

[[ -d "$SRC_DIR" ]] || die "入力ディレクトリが無い: $SRC_DIR"
[[ -n "$MLIT_FILE" ]] || resolve_src_encoding
mkdir -p "$INSPECT_DIR"

args=(
  "$SRC_DIR"
  --dataset-id "$DATASET_ID"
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
[[ -n "$SRC_PATTERN" ]] && args+=(--pattern "$SRC_PATTERN")
[[ "$NUM_FACTOR" != auto ]] && args+=(--factor "$NUM_FACTOR")
[[ "$NUM_UNIT" != auto ]] && args+=(--unit "$NUM_UNIT")
[[ -n "$MLIT_FILE" ]] && args+=(--mlit-file "$MLIT_FILE" --src-encoding "$SRC_ENCODING")

python3 "$TOOLS_DIR/inspect_inputs.py" "${args[@]}"

log "完了: $INSPECT_DIR/report.md"
