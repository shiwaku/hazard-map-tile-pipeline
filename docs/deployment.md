# 公開デモの更新と復旧

[公開デモ](https://shiwaku.github.io/hazardmap-tile-pipeline/)のタイルは**データ更新時に手元で生成・検証**します。GitHub ActionsはPRの回帰テストと、検証済みデータを使ったPagesの更新を担当します。

| 場所 | 保管・配信するもの |
|---|---|
| Gitリポジトリ | コード、設定例、[公開対象のID・順序、タグ、SHA-256](../config/pages-tiles.json) |
| [GitHub Releases](https://github.com/shiwaku/hazard-map-tile-pipeline/releases) | 版ごとの `datasets.json` と `<ID>.pmtiles`。元データ・XYZ・ビューワ本体は添付しません |
| GitHub Pages | ビューワ、[データセット一覧](https://shiwaku.github.io/hazardmap-tile-pipeline/datasets.json)、各PMTiles。地図は同じ配信元にHTTP Rangeで必要な範囲を要求します |

[初回の公開版](https://github.com/shiwaku/hazard-map-tile-pipeline/releases/tag/tiles-2026-12-30.1)は洪水8レイヤーです。PMTilesの合計は107,209,816バイト、一覧を含む9ファイルの合計は107,236,676バイトです。最大の1ファイルは名古屋市の浸水深の数値レイヤーで81,616,151バイトです。

## 変更ごとに必要な作業

| 変更 | PRで動く処理 | mainへのマージ後 |
|---|---|---|
| 公開リンクを掲載するREADME（ルート・`data`・`docs`）、`docs/deployment.md`、`docs/design.md` | Pagesでリンクと公開設定を照合し、ビューワをテスト・ビルド | 公開内容は変わりません |
| 上記以外のMarkdownのみ | なし | 公開内容は変わりません |
| 読み込み、変換、入力設定、凡例 | [Pipeline tests](../.github/workflows/pipeline.yml)で合成データと同梱の参照表を検査 | 公開データはそのままです |
| ビューワ、配信処理、公開設定 | [Pages](../.github/workflows/pages.yml)で設定・地点照会のテストとビルド | 指定版を取得・検証し、Pagesを更新します |
| 公開対象の入れ替え | 先に手元で生成し、Releaseを作成。公開設定をPRに含める | 公開設定のマージ後に版が切り替わります |

両方のワークフローに該当するPRでは両方が動きます。Pages用のテストだけの変更はPRの検査までです。新しい水害や指標の読み込みを実装しても、[検証用の設定](../config/validation/)が公開対象に加わることはありません。

## ビューワだけを更新する

`viewer/` を変更し、[回帰テスト](validation.md#回帰テスト)の結果を確認してPRを作ります。公開設定は既存の版のままにします。手元で同じ配信構成を確認するには、Node.js 22、Python 3.11以上、GitHub CLIを用意し、ルートで実行します。

```bash
(cd viewer && npm ci && npm run build)
python3 tools/pages_tiles.py install viewer/dist
```

[install](../tools/pages_tiles.py) は設定にあるファイルのみを一時フォルダに取得します。SHA-256、ID・順序、相対パス、WebP指定を照合してから `viewer/dist/` にコピーします。出力先にはビルド済みの `index.html` が必要です。既存の一覧やPMTilesがある場合はビューワのビルドからやり直します。

## データを更新する

### 1. 手元で生成・検証する

[変換環境](../README.md#準備)を用意し、公開用のデータだけを置いた作業ディレクトリで実行します。下記は初回の8レイヤーをすべて作る例です。検証済みのPMTilesがそろっていれば手順2に進めます。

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

- ZIPは同名のキャッシュを再利用します。配布元の更新時は `./scripts/00_fetch_data.sh "$conf" --force` で再取得します。手動で配置した標準メッシュなど、`FETCH_URL` のない設定では取得を省きます。
- [犀川の1 cm刻みで生じる区分差](validation.md#数値と区分の全ズーム比較)と新たな差を区別します。標準メッシュを初めて収録するときは[原典と画素の照合](validation.md#標準入力の検証)も行います。
- `pack_pmtiles.py` は[最大ズーム・収録位置・検査地点](validation.md#生成タイルの検査)を確認し、全ズームの座標と復号後のRGBAを元PNGと照合します。この時点の `_site/` は公開対象を絞る前の作業用です。

### 2. 公開するファイルを確定する

[公開条件](../config/pages-layers.json)を公開用設定例と原典に照らして確認します。IDごとに災害種別、指標、単位、形式、数値なら係数とオフセット、値のある検査地点を経度・緯度の順で記録します。現在の8レイヤーには固定版で値を確認した地点を各2か所登録しています。新しいIDや原典の改訂で条件が変わるときは、収録前にこのファイルを更新します。

生成に使用したコミットと[出典・加工内容・利用条件](../data/README.md#サンプルと検証データ)を確認します。未使用の `tiles-YYYY-MM-DD.N` タグと、まだ存在しない出力先を用意します。以下のタグは記入例です。

```bash
tag=tiles-2026-12-30.2
dir="output/$tag"
python3 tools/pages_tiles.py prepare "$tag" _site "$dir"
python3 tools/pages_tiles.py verify "$dir"
git diff -- config/pages-tiles.json
```

`prepare` は一時コピーで公開条件とPMTiles内の情報を照合します。最大ズームの宣言とヘッダー・実収録内容の一致や、検査地点の画素も確認します。不一致なら出力先を作成せず、公開設定を保持します。成功すると新規フォルダに対象のPMTilesと一覧をまとめます。**このコマンドが `config/pages-tiles.json` を更新します。** 差分でタグ、全IDの順序、ハッシュを確認します。収録対象を変える場合だけ `--layers` に新しい公開順で**全ID**を指定し、対応する公開用設定例を `config/<ID>.conf.example` に置きます。

### 3. Releaseを作り、取得まで検証する

生成に使ったコミットがGitHubにあり、手元の `HEAD` と一致することを確認します。Releaseには手順2の新規フォルダに集めたデータだけを添付します。説明文は実際の対象に合わせます。

```bash
gh release create "$tag" "$dir/datasets.json" "$dir"/*.pmtiles \
  --target "$(git rev-parse HEAD)" --latest=false --title "$tag" \
  --notes "洪水ハザードマップの公開データを加工。各レイヤーの出典は datasets.json の attribution を参照。"
(cd viewer && npm ci && npm run build)
python3 tools/pages_tiles.py install viewer/dist
```

### 4. 公開設定をマージする

取得と照合に成功したら、`config/pages-tiles.json` の変更をPRでレビューし、マージします。Release作成だけではデモは切り替わりません。Pagesの完了後に公開中の一覧のID・順序・対象ファイルと、[Range応答](design.md#開発と公開)を確認します。

## 失敗時の切り分けと復旧

| 状況 | 対応 |
|---|---|
| `verify` で欠落やSHA-256の不一致 | 同じタグのファイルと設定を使ったか確認します。公開済みの添付ファイルは上書きせず、内容を修正するときは新しい版を作ります |
| `install` で停止 | Releaseの公開状態、ファイル名、タグ、GitHub CLIの参照先とビルド先を確認します。照合が通るまでPagesへアップロードされません |
| 公開後にデータを戻したい | 以前の版の `config/pages-tiles.json` と対応する `config/pages-layers.json` を復元するPRを作り、マージします。復旧に使う過去のReleaseは残します |
