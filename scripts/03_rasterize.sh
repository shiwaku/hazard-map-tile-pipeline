#!/usr/bin/env bash
# Step 3: ラスタライズ。ポリゴンをメッシュ解像度のグリッドに焼き、
# 続けて nearest neighbor で UPSCALE 倍に拡大する。
#
# 拡大は値の複製。元の情報量は増えない。bilinear 等は隣接ランクの色を混ぜるため使わない。

STEP_NAME="03_rasterize"
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"
load_config "${1:-}"
require_cmd gdal_rasterize gdalwarp gdalinfo
pipeline_state start 3

tile_type="$(decision tile_type)"
grid_srs="$(decision grid_srs)"
[[ -n "$grid_srs" ]] || die "格子の CRS が無い。Step 1 から実行すること"
[[ "$UPSCALE" =~ ^[1-9][0-9]*$ ]] || die "UPSCALE は正の整数にすること"
if [[ "$grid_srs" == "EPSG:4326" ]]; then
  dx="$(decision lon_step_deg)"
  dy="$(decision lat_step_deg)"
else
  dx="$(decision mesh_side_m)"
  dy="$dx"
fi
if [[ "$grid_srs" == "EPSG:4326" && -z "$MLIT_FILE" ]]; then
  extent_args=(-tap)
else
  read -r -a bounds <<< "$(decision grid_bounds)"
  [[ ${#bounds[@]} == 4 ]] || die "格子の範囲が無い。Step 1 から実行すること"
  # 原点を保持する投影格子と、メッシュコードで位置が確定した地域メッシュ。
  extent_args=(-te "${bounds[@]}")
fi
[[ -n "$dx" && -n "$dy" ]] || die "メッシュ間隔が inputs.json に無い。MESH_SIZE を明示すること"

IN_GPKG="$WORK_DIR/prepared.gpkg"
[[ -f "$IN_GPKG" ]] || die "$IN_GPKG が無い。先に 02_prepare.sh を実行すること"

GRAY_TIF="$WORK_DIR/value.tif"
HIRES_TIF="$WORK_DIR/value_hires.tif"

# 値の型: ランクは整数、値は実数。
# 凡例の透明コードを背景に使う。0 が有効な区分の凡例にも対応する。
# 実数値は 0 が有効値になりうるため、nodata を別に立てる。
if [[ "$tile_type" == "palette" ]]; then
  ot="Int32"; init="$(decision nodata_rank)"; nodata_args=()
  [[ -n "$init" ]] || init=0
  if [[ "$init" != 0 ]]; then nodata_args=(-a_nodata "$init"); fi
  log "区分ラスターを作る（$init = 透明）"
else
  ot="Float32"; init=-9999; nodata_args=(-a_nodata -9999)
  log "実数値ラスターを作る（-9999 = 無効値）"
fi

log "解像度: $grid_srs で $dx × $dy"

run gdal_rasterize \
  -a _value \
  -init "$init" \
  "${nodata_args[@]}" \
  -ot "$ot" \
  -tr "$dx" "$dy" \
  "${extent_args[@]}" \
  -co COMPRESS=DEFLATE -co PREDICTOR=2 -co TILED=YES \
  -l prepared \
  "$IN_GPKG" "$GRAY_TIF"

if [[ "$(decision representation)" == "category" ]]; then
  run python3 "$TOOLS_DIR/check_category_coverage.py" "$IN_GPKG" "$GRAY_TIF" "$init"
fi

if [[ "$UPSCALE" -gt 1 ]]; then
  read -r hi_x hi_y < <(python3 -c 'import sys
x, y, n = map(float, sys.argv[1:])
print(x/n, y/n)' "$dx" "$dy" "$UPSCALE")
  log "高解像度化: ${UPSCALE}倍（nearest neighbor）→ $hi_x × $hi_y"
  run gdalwarp \
    -tr "$hi_x" "$hi_y" \
    -r near \
    -of GTiff \
    -co COMPRESS=DEFLATE -co PREDICTOR=2 -co TILED=YES \
    -overwrite \
    "$GRAY_TIF" "$HIRES_TIF"
else
  cp -f "$GRAY_TIF" "$HIRES_TIF"
fi

gdalinfo -stats "$HIRES_TIF" | sed -n '/Size is/p;/Minimum=/p'
pipeline_state finish 3
log "完了: $HIRES_TIF"
