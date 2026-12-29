# hazard-map-tile-pipeline

ハザードマップのポリゴンを地図タイルに変換します。付属のビューワで地図をクリックすると、浸水深や浸水継続時間を確認できます。
区分を色で表す**パレットPNG**と、値をRGBに記録する**数値PNG**に対応しています。
配信用には画素値を保てる**可逆WebP**に変換し、1レイヤーずつ**PMTiles**にまとめます。

## 公開デモ

表からレイヤーを開き、地図をクリックしてください。「区分」では「1 m以上3 m未満」のような範囲、「数値」では「1.0470 m」のような値が表示されます。数値レイヤーの色の濃さは浸水の程度を表しません。

| 地域 | 浸水深 | 浸水継続時間 |
|---|---|---|
| 名古屋市 | [区分](https://shiwaku.github.io/hazard-map-tile-pipeline/?layer=nagoya-depth-palette)・[数値（m）](https://shiwaku.github.io/hazard-map-tile-pipeline/?layer=nagoya-depth-numeric) | [区分](https://shiwaku.github.io/hazard-map-tile-pipeline/?layer=nagoya-duration-palette)・[数値（分、推定）](https://shiwaku.github.io/hazard-map-tile-pipeline/?layer=nagoya-duration-numeric) |
| 石川県・犀川 | [区分](https://shiwaku.github.io/hazard-map-tile-pipeline/?layer=ishikawa-saigawa-palette)・[数値（m）](https://shiwaku.github.io/hazard-map-tile-pipeline/?layer=ishikawa-saigawa-numeric) | — |
| 高知県・宇治川 | [区分](https://shiwaku.github.io/hazard-map-tile-pipeline/?layer=ksj-flood-ujigawa) | [区分](https://shiwaku.github.io/hazard-map-tile-pipeline/?layer=ksj-duration-ujigawa) |

名古屋市の継続時間は配布属性に単位の明記がないため、[市の公式図と照合して分と推定](docs/validation.md#単位と公開範囲)しています。
宇治川の元データは区分コードのみで、実際の深さや時間は復元できません。

## 準備

Bash 4 以上を使い、リポジトリのルートから実行します。Conda で環境を作成する例です。

```bash
conda create -n hazard-tiles --override-channels -c conda-forge \
  python=3.12 gdal=3.13.4 libgdal-core=3.13.4 numpy pillow pip
conda activate hazard-tiles
python -m pip install pmtiles==3.8.1
```

## サンプルを変換する

まず、データ量の小さい宇治川の浸水深を変換します。別の地域や指標を試す場合は `conf` を[設定例](docs/usage.md#設定例を選ぶ)から選びます。

```bash
conf=config/ksj-flood-ujigawa.conf.example
./scripts/00_fetch_data.sh "$conf"
./scripts/run_pipeline.sh "$conf"
```

`output/ksj-flood-ujigawa/tiles/` にXYZタイル `{z}/{x}/{y}.png`、`tiles.json`、区分の凡例 `legend.json` ができます。

## PMTilesを作成して地図で見る

Node.js 22 と npm を用意し、初回とビューワの変更時に1行目を実行します。

```bash
(cd viewer && npm ci && npm run build)
./scripts/serve.sh
```

`serve.sh` は `output/` の各レイヤーを `_site/<DATASET_ID>.pmtiles` にまとめ、全タイルの座標と画素値を元のPNGと照合してからサーバーを起動します。
[ローカル地図](http://127.0.0.1:8080/)でレイヤーを選び、「この範囲へ」を押して地図をクリックしてください。

[公開デモ](https://shiwaku.github.io/hazard-map-tile-pipeline/)では、[GitHub Actions](.github/workflows/pages.yml) が8レイヤーを再生成し、ビューワ、[データセット一覧](https://shiwaku.github.io/hazard-map-tile-pipeline/datasets.json)、PMTilesをGitHub Pagesで配信します。
元データ、PNGタイル、PMTilesはGitの管理対象外です。別のサーバーで配信する場合は[HTTP Rangeに対応した環境](docs/design.md#開発と公開)を使ってください。

## 手元のデータを変換する

1. `data/sample/` に[公開データのポリゴン](data/README.md)（シェープファイル、GeoJSON、GeoPackage、FlatGeobuf）を置きます。
2. [設定テンプレート](config/sample.conf.example)を `config/sample.conf` にコピーし、`VALUE_FIELD` に属性名を指定します。
3. 下表に従って出力形式を選びます。区分コードだけのデータはパレットPNGで出力します。実数値のデータはどちらの形式でも出力できます。

| 出力 | `TILE_TYPE` | 設定する項目 |
|---|---|---|
| パレットPNG | `palette` | `RANK_DEF` に[凡例のJSON](colors/)を指定 |
| 数値PNG | `numeric` | `NUM_UNIT` に単位、`NUM_FACTOR` に刻み幅を指定 |

設定を保存し、変換して地図で確認します。

```bash
./scripts/run_pipeline.sh config/sample.conf
./scripts/serve.sh
```

[設定と操作](docs/usage.md)　[設計と配信](docs/design.md)　[検証結果](docs/validation.md)　[データの出典と利用条件](data/README.md)　[ライセンス](LICENSE)
