#!/usr/bin/env bash
# Step 3: ラスタライズ。ポリゴンをメッシュ解像度のグリッドに焼き、
# 続けて nearest neighbor で UPSCALE 倍に拡大する。
#
# 拡大は値の複製。元の情報量は増えない。bilinear 等は隣接ランクの色を混ぜるため使わない。

STEP_NAME="03_rasterize"
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"
load_config "${1:-}"
require_cmd gdal_rasterize gdalwarp gdalinfo

tile_type="$(decision tile_type)"
grid_srs="$(decision grid_srs)"
[[ -n "$grid_srs" ]] || die "格子の CRS が無い。Step 1 から実行すること"
[[ "$UPSCALE" =~ ^[1-9][0-9]*$ ]] || die "UPSCALE は正の整数にすること"
if [[ "$grid_srs" == "EPSG:4326" ]]; then
  dx="$(decision lon_step_deg)"
  dy="$(decision lat_step_deg)"
  extent_args=(-tap)
else
  dx="$(decision mesh_side_m)"
  dy="$dx"
  read -r -a bounds <<< "$(decision grid_bounds)"
  [[ ${#bounds[@]} == 4 ]] || die "投影格子の範囲が無い。Step 1 から実行すること"
  # -tap では、座標 0 からメッシュ幅の整数倍だけずれた格子しか指定できない。
  extent_args=(-te "${bounds[@]}")
fi
[[ -n "$dx" && -n "$dy" ]] || die "メッシュ間隔が inputs.json に無い。MESH_SIZE を明示すること"

IN_GPKG="$WORK_DIR/prepared.gpkg"
[[ -f "$IN_GPKG" ]] || die "$IN_GPKG が無い。先に 02_prepare.sh を実行すること"

GRAY_TIF="$WORK_DIR/value.tif"
HIRES_TIF="$WORK_DIR/value_hires.tif"

# 値の型: ランクは整数、値は実数。
# ランクの 0 は「浸水なし」を意味する実データ値なので -init 0 でよい。
# 実数値は 0 が有効値になりうるため、nodata を別に立てる。
if [[ "$tile_type" == "palette" ]]; then
  ot="Int32"; init=0; nodata_args=()
  log "ランクラスターを作る（0 = 浸水なし）"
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
log "完了: $HIRES_TIF"
