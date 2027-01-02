#!/usr/bin/env bash
# Step 4: タイル生成。
#
#   palette: ランクラスター → gdaldem color-relief -exact_color_entry → gdal raster tile
#   numeric: 実数値ラスター → tools/encode_numeric.py で RGBA に符号化 → gdal raster tile
#
# 縮小方法は既定 near。average / bilinear を使うと、下位ZLのタイルに
# 「凡例に無い色」や「元の値と対応しない画素値」が現れて、どちらの仕様からも外れる。
# near はどのバンドも同じ元ピクセルを採るため、色の組み合わせが崩れない。

STEP_NAME="04_make_tiles"
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"
load_config "${1:-}"
require_cmd gdal
require_python_gdal
tile_action="$(pipeline_state start 4)"
[[ "$TILE_RESAMPLING" == "near" || "$TILE_RESAMPLING" == "nearest" ]] \
  || die "値と階級を保持するため TILE_RESAMPLING は near を指定すること"
[[ "$TILE_FORMAT" == "png" ]] || die "パレット・数値タイルには TILE_FORMAT=png を指定すること"
grid_srs="$(decision grid_srs)"
[[ -n "$grid_srs" ]] || die "格子の CRS が無い。Step 1 から実行すること"
log "$(gdal --version) / Python GDAL $(python3 -c 'from osgeo import gdal; print(gdal.VersionInfo("RELEASE_NAME"))')"
log "ラスタライズ用 CRS=$grid_srs / UPSCALE=$UPSCALE"

tile_type="$(decision tile_type)"
min_zoom="$(decision min_zoom)"
max_zoom="$(decision max_zoom)"

HIRES_TIF="$WORK_DIR/value_hires.tif"
[[ -f "$HIRES_TIF" ]] || die "$HIRES_TIF が無い。先に 03_rasterize.sh を実行すること"

RGBA="$WORK_DIR/rgba.vrt"

if [[ "$tile_type" == "palette" ]]; then
  require_cmd gdaldem
  [[ -n "$RANK_DEF" ]] || die "RANK_DEF が未設定"
  CMAP="$WORK_DIR/colormap.txt"
  run python3 "$TOOLS_DIR/rankdef.py" "$RANK_DEF" --emit colormap -o "$CMAP"
  log "カラーマップ: $CMAP"
  # -exact_color_entry: 定義した値に完全一致した画素だけ着色する。
  # 補間色を作らせないことがパレットPNGの前提（凡例に無い色を出さない）。
  run gdaldem color-relief "$HIRES_TIF" "$CMAP" "$RGBA" -of VRT -alpha -exact_color_entry
else
  RGBA="$WORK_DIR/rgba.tif"
  run python3 "$TOOLS_DIR/encode_numeric.py" "$HIRES_TIF" "$RGBA" \
    --factor "$NUM_FACTOR" --offset "$NUM_OFFSET" --src-nodata -9999
fi

if [[ "$grid_srs" != "EPSG:4326" ]]; then
  run python3 "$TOOLS_DIR/align_xyz.py" "$RGBA" "$WORK_DIR/xyz.vrt" --zoom "$max_zoom"
  RGBA="$WORK_DIR/xyz.vrt"
fi

tile_args=(
  --tiling-scheme WebMercatorQuad --convention xyz --format PNG --tile-size 256
  --min-zoom "$min_zoom" --max-zoom "$max_zoom"
  --resampling nearest --overview-resampling nearest
  --num-threads "$PROCESSES" --webviewer none --skip-blank
)
if [[ "$tile_action" == resume ]]; then
  tile_args+=(--resume)
  rm -f "$TILES_DIR/tiles.json" "$TILES_DIR/legend.json"
else
  rm -rf "$TILES_DIR"
fi
mkdir -p "$TILES_DIR"
# 前の世代を取り除いてから、同じ条件で中断・再開できるようにする。
pipeline_state ready 4
run gdal raster tile "${tile_args[@]}" "$RGBA" "$TILES_DIR"

n="$(find "$TILES_DIR" -name "*.${TILE_FORMAT}" | wc -l)"
[[ "$n" -gt 0 ]] || die "有効な PNG タイルが無い"
size="$(du -sh "$TILES_DIR" | cut -f1)"
pipeline_state finish 4
log "完了: $n タイル / $size （$TILES_DIR）"
