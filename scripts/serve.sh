#!/usr/bin/env bash
# 公開用と同じPMTilesを作成し、HTTP Rangeに対応するViteで配信する。
#   ./scripts/serve.sh [ポート番号]
# XYZを直接確認する場合は (cd viewer && npm run dev) を使う。

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${1:-${PORT:-8080}}"

"$REPO_ROOT/scripts/build_site.sh"
cd "$REPO_ROOT/viewer"
exec npm run preview -- --outDir ../_site --host 127.0.0.1 --port "$PORT" --strictPort
