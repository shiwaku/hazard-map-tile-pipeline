#!/usr/bin/env bash
# 公開用サイトを組み立てる。既定の出力先は _site/。
# 事前に viewer/dist と、WebP対応の Pillow および pmtiles が必要。
#   ./scripts/build_site.sh [出力先]

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUTPUT_DIR="$REPO_ROOT/output"
DIST_DIR="$REPO_ROOT/viewer/dist"
SITE_DIR="${1:-$REPO_ROOT/_site}"

die() { printf '[build_site] エラー: %s\n' "$*" >&2; exit 1; }

[[ -d "$OUTPUT_DIR" ]] || die "output/ が無い。先に ./scripts/run_pipeline.sh を実行すること"
[[ -f "$DIST_DIR/index.html" ]] || die "先に (cd viewer && npm ci && npm run build) を実行すること"

# output/ には旧版のビューワも置かれるため、出力先に指定させない。
mkdir -p "$SITE_DIR"
[[ ! "$SITE_DIR" -ef "$OUTPUT_DIR" ]] || die "output/ は入力元です。別の出力先を指定してください"
if [[ ! -f "$SITE_DIR/datasets.json" && -n "$(find "$SITE_DIR" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
  die "出力先は空のディレクトリか、前回生成したサイトを指定してください: $SITE_DIR"
fi

# 変換・照合が完了するまで前回のプレビューを残す。
staging="$(mktemp -d "$SITE_DIR/.build-XXXXXXXX")"
trap 'rm -rf -- "$staging"' EXIT
python3 "$REPO_ROOT/tools/pack_pmtiles.py" "$OUTPUT_DIR" "$staging"
cp -R "$DIST_DIR/." "$staging/"
chmod 644 "$staging"/*.pmtiles

# 旧版のXYZや今回の収録対象から外れたレイヤーが残らないようにする。
find "$SITE_DIR" -mindepth 1 -maxdepth 1 ! -name "$(basename "$staging")" -exec rm -rf -- {} +
mv "$staging"/* "$SITE_DIR/"
printf '[build_site] 完了: %s (%s)\n' "$SITE_DIR" "$(du -sh "$SITE_DIR" | cut -f1)"
