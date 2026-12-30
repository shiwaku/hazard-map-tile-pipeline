# 公開デモの更新

[公開デモ](https://shiwaku.github.io/hazard-map-tile-pipeline/)はビューワ、`datasets.json`、各レイヤーのPMTilesを同じディレクトリから配信する。データの保管先は[GitHub Releases](https://github.com/shiwaku/hazard-map-tile-pipeline/releases)で、地図の表示や地点照会の際はGitHub PagesにHTTP Rangeでアクセスする。

| 変更 | PRで実行する処理 | mainで実行する処理 |
|---|---|---|
| ビューワ、公開設定、配信処理 | 設定の検査、テスト、ビューワのビルド | ビルド、固定した版の取得・照合、Pagesの更新 |
| 変換処理、色、入力設定 | 小さな合成データと同梱の参照表による回帰テスト | なし |
| README・資料だけ | なし | なし |

[Pages](../.github/workflows/pages.yml) と [Pipeline tests](../.github/workflows/pipeline.yml) の両方に関係する変更では、PRで両方のテストが動く。自治体などからの原本取得や公開用のタイル生成はどちらのワークフローでも行わない。

## ビューワだけを更新する

`viewer/` の変更をPRにする。マージすると [config/pages-tiles.json](../config/pages-tiles.json) のタグとSHA-256で固定したファイルを再利用する。新しいデータを公開するまで、この設定は変更しない。

手元でPagesと同じ構成を組み立てる場合は、Node.js 22、Python 3.11以上、GitHub CLIを用意する。リポジトリのルートで実行する。

```bash
(cd viewer && npm ci && npm run build)
python3 tools/pages_tiles.py install viewer/dist
```

[配信用の処理](../tools/pages_tiles.py)は指定したファイルだけを一時ディレクトリに取得し、全ファイルのSHA-256、レイヤーのID・順序・相対パスを検査する。不一致や欠落があればPagesへのアップロード前に停止し、前回の公開内容が残る。再実行するときはビューワのビルドからやり直す。

## データを更新する

### 1. 手元で生成・検証する

[生成環境](../README.md#準備)を用意し、公開用のデータだけを置いた作業ディレクトリで実行する。すでに検証したPMTilesがある場合は手順2に進める。

```bash
set -euo pipefail
ids=$(python3 -c 'import json; print(*json.load(open("config/pages-tiles.json"))["layers"], sep="\n")')
while read -r id; do
  conf="config/$id.conf.example"
  ./scripts/00_fetch_data.sh "$conf"
  ./scripts/run_pipeline.sh "$conf"
  python3 tools/validate_tiles.py "output/$id/tiles"
done <<< "$ids"

for id in nagoya-depth nagoya-duration; do
  python3 tools/compare_tile_pairs.py "output/$id-numeric/tiles" "output/$id-palette/tiles" --strict
done
python3 tools/compare_tile_pairs.py output/ishikawa-saigawa-numeric/tiles output/ishikawa-saigawa-palette/tiles
python3 tools/pack_pmtiles.py output _site
```

取得済みのZIPは再利用される。配布元で同名のZIPが更新された場合は、該当する `00_fetch_data.sh` の第2引数に `--force` を渡す。犀川の丸めによる[既知の区分差](validation.md#数値と区分の全ズーム比較)と、新しい差を区別する。PMTiles作成時は全タイルの座標と復号後のRGBAを元PNGと照合する。

### 2. 公開対象を選び、新しい版を作る

`tiles-YYYY-MM-DD.N` 形式の未使用のタグを決める。次は同日に2回目の更新をする例。

```bash
tag=tiles-2026-12-30.2
dir="output/$tag"
python3 tools/pages_tiles.py prepare "$tag" _site "$dir"
python3 tools/pages_tiles.py verify "$dir"
git diff -- config/pages-tiles.json
```

`prepare` は設定にあるIDのPMTilesだけを新規ディレクトリへコピーし、各アーカイブのメタデータから `datasets.json` を作り、タグと各ファイルのSHA-256を設定に書き戻す。収録対象を変える場合だけ、`--layers` に公開順で全IDを渡す。公開用の設定例は `config/<ID>.conf.example` に置く。

### 3. Releaseの公開後に設定をマージする

[出典と利用条件](../data/README.md)と加工内容を確認する。検証専用のデータやビューワ本体を含めず、生成した公開対象だけを新しいタグに添付する。生成に使用したコミットを `--target` に指定する。

```bash
gh release create "$tag" "$dir/datasets.json" "$dir"/*.pmtiles \
  --target "$(git rev-parse HEAD)" --latest=false --title "$tag" \
  --notes "洪水ハザードマップの公開データを加工。各レイヤーの出典は datasets.json の attribution を参照。"
(cd viewer && npm ci && npm run build)
python3 tools/pages_tiles.py install viewer/dist
```

取得と照合に成功したら、`config/pages-tiles.json` の変更をPRでレビューしてマージする。Releaseの作成だけでは公開デモは切り替わらない。元の版に戻すときは設定ファイルを以前の内容に戻してマージする。過去のReleaseは上書きしない。
