#!/usr/bin/env bash
# Step 1: 入力検査。auto 値を解決して inspect/{inputs.json,report.md} に残す。
# 後続の工程で検査結果と処理条件を照合できるようにする。

STEP_NAME="01_inspect"
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"
load_config "${1:-}"
require_python_gdal

[[ -d "$SRC_DIR" ]] || die "入力ディレクトリが無い: $SRC_DIR"
mkdir -p "$INSPECT_DIR"

pipeline_state start 1
python3 "$TOOLS_DIR/inspect_inputs.py" "${INSPECT_ARGS[@]}"
pipeline_state finish 1

log "完了: $INSPECT_DIR/report.md"
