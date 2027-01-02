#!/usr/bin/env bash
# Step 2: 前処理。入力を 1 つの GPKG にまとめ、検査で決めた格子の CRS に揃え、
# 値属性を `_value` という固定名の整数（または実数）カラムに正規化する。
#
# 属性名は案件ごとにばらばらなので、ここで一度だけ正規化して以降を単純にする。
# 実数値 → パレットPNG の場合は、ここでランク定義のしきい値に従ってランクに分類する。

STEP_NAME="02_prepare"
source "$(dirname "${BASH_SOURCE[0]}")/lib/common.sh"
load_config "${1:-}"
require_cmd ogr2ogr
pipeline_state start 2

value_field="$(decision value_field)"
value_kind="$(decision value_kind)"
tile_type="$(decision tile_type)"
src_srs="$(decision srs)"
grid_srs="$(decision grid_srs)"
[[ -n "$grid_srs" ]] || die "格子の CRS が無い。Step 1 から実行すること"
log "入力 $src_srs → ラスタライズ用 $grid_srs"

mkdir -p "$WORK_DIR"
OUT_GPKG="$WORK_DIR/prepared.gpkg"
LAYER="prepared"

# NULL や明示された透明コードで、重なる有効な区分を上書きしない。
field="\"${value_field//\"/\"\"}\""
where="$field IS NOT NULL"
if [[ "$value_kind" == "rank" ]]; then
  nodata="$(decision nodata_rank)"
  [[ -z "$nodata" ]] || where+=" AND $field <> $nodata"
fi

# 値カラムの作り方を決める
if [[ "$value_kind" == "depth" && "$tile_type" == "palette" ]]; then
  [[ -n "$RANK_DEF" ]] || die "実数値をパレットPNGにするにはランク定義 (RANK_DEF) が必要"
  value_expr="$(python3 "$TOOLS_DIR/rankdef.py" "$RANK_DEF" --emit sql --field "$value_field" \
                 | sed 's/ AS rank$/ AS _value/')"
  log "実数値 → ランク分類を適用する（$(basename "$RANK_DEF")）"
elif [[ "$tile_type" == "numeric" ]]; then
  # 先頭の入力が整数列でも、後続の実数を整数に切り捨てずに追記する。
  value_expr="CAST($field AS REAL) AS _value"
else
  value_expr="$field AS _value"
fi

convert_one() {
  local src="$1" layer_name="$2" makevalid="$3" first="$4" encoding="$5"
  local -a cmd=(ogr2ogr -f GPKG)
  [[ -z "$encoding" ]] || cmd+=(-oo "ENCODING=$encoding")
  [[ $first -eq 1 ]] || cmd+=(-update -append)
  if [[ "$grid_srs" == "$src_srs" ]]; then
    cmd+=(-a_srs "$grid_srs")
  else
    cmd+=(-s_srs "$src_srs" -t_srs "$grid_srs")
  fi
  cmd+=(
    -nln "$LAYER"
    -nlt MULTIPOLYGON
    -dialect SQLITE
    -sql "SELECT geometry AS geom, $value_expr FROM \"${layer_name//\"/\"\"}\" WHERE $where"
  )
  [[ "$makevalid" == "true" ]] && cmd+=(-makevalid)
  [[ $first -eq 1 ]] && cmd+=(-lco SPATIAL_INDEX=YES)
  cmd+=("$OUT_GPKG" "$src")
  "${cmd[@]}"
}

conversion_inputs() {
  # 検査済みの一覧（標準入力では mlit.gpkg のみ）をその順で読む。
  # パス・レイヤー名・有効件数・文字コードを NUL 区切りで引き渡す。
  python3 - "$INPUTS_JSON" <<'PY'
import json, sys
from pathlib import Path

files = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))["files"]
sys.stdout.buffer.write(b"".join(
    value.encode("utf-8") + b"\0"
    for item in files
    for value in (Path(item["path"]).as_posix(), item["layer"], str(item["checked"]["valid"]), item["src_encoding"])
))
PY
}

# 入力をすべて 1 つの GPKG にまとめる。-makevalid の有無はデータセット全体で
# 揃える（ファイルごとに切り替えると、失敗した append の残骸と正常分の区別が
# つかず二重登録になりうる）。やり直すときは GPKG ごと作り直す。
#
# 戻り値: 0=成功 / 1=ogr2ogr が失敗 / 2=件数・形状の照合に失敗
convert_all() {
  local makevalid="$1"
  local first=1 count=0 before=0 src layer_name expected encoding

  rm -f "$OUT_GPKG"
  while IFS= read -r -d '' src && IFS= read -r -d '' layer_name &&
        IFS= read -r -d '' expected && IFS= read -r -d '' encoding; do
    log "変換: $(basename "$src") (レイヤ: $layer_name)"
    convert_one "$src" "$layer_name" "$makevalid" "$first" "$encoding" || return 1
    python3 "$TOOLS_DIR/check_prepared.py" "$OUT_GPKG" "$src" "$before" "$expected" || return 2
    before=$(( before + expected ))
    log "  → $expected 件追加（累計 $before 件）"
    first=0
    count=$(( count + 1 ))
  done < <(conversion_inputs)

  [[ $count -gt 0 ]] || die "入力が 1 件も無い: $SRC_DIR"
  CONVERTED_FILES=$count
  CONVERTED_TOTAL=$before
  return 0
}

# -makevalid で件数・形状の照合に失敗した場合や、閉じていないリングなどで
# ogr2ogr が失敗した場合は、修復を外して全ファイルを再変換する。
rc=0
convert_all "$MAKEVALID" || rc=$?
if [[ $rc -ne 0 ]]; then
  if [[ "$MAKEVALID" != "true" ]]; then
    [[ $rc -ne 2 ]] || die "変換後の件数・形状を確認できない: $SRC_DIR"
    die "ogr2ogr が失敗した（-makevalid は使っていない）: $SRC_DIR"
  fi
  case $rc in
    1) warn "-makevalid で ogr2ogr が失敗した。-makevalid 無しでやり直す" ;;
    2) warn "-makevalid で件数・形状の照合に失敗した。-makevalid 無しでやり直す" ;;
  esac
  rc=0
  convert_all "false" || rc=$?
  [[ $rc -eq 0 ]] || die "-makevalid 無しでも変換できなかった: $SRC_DIR"
fi

count="$CONVERTED_FILES"
total="$CONVERTED_TOTAL"
pipeline_state finish 2
log "完了: $OUT_GPKG（$count ファイル / $total フィーチャ）"
