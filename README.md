# hazard-map-tile-pipeline

洪水・内水・高潮・津波の浸水想定データから、地図をクリックして値を読める **PMTiles** を作ります。国土交通省の[浸水想定区域図データ電子化ガイドライン 第5.1版](https://www.mlit.go.jp/river/shishin_guideline/bousai/saigai/tisiki/syozaiti/pdf/e-guideline.pdf)に沿うメッシュCSV・シェープファイルを主な入力とします。

[公開デモを開く](https://shiwaku.github.io/hazardmap-tile-pipeline/)　[対応ファイルと検査項目](docs/mlit.md)　[設定例](docs/usage.md)　[検証結果](docs/validation.md)　[資料一覧](docs/README.md)

## 入力を選ぶ

1つの設定で、1つの想定条件と指標を1レイヤーにします。たとえば、同じ河川の浸水深と浸水継続時間には別々のIDを付けます。

| 手元にあるもの | 使う設定 | 確認できること |
|---|---|---|
| 電子化ガイドラインの `MAXALL`、破堤点別・ケース別などのメッシュ | [標準入力](config/mlit.conf.example)で `HAZARD_TYPE` と `MLIT_FILE` を指定 | ファイルごとに決まる浸水深、時間、流速、基準水位、浸水頻度など。[対象一覧](docs/mlit.md#対象ファイル)に限定 |
| 国土数値情報 A31a の区分ポリゴン | [宇治川の設定例](config/ksj-flood-ujigawa.conf.example)で属性と凡例を対応付ける | 「1 m以上3 m未満」などの範囲。区分コードから実数値は復元できません |
| 自治体独自の属性や投影格子のポリゴン | [従来の設定](docs/usage.md#手元のデータに合わせる)で指標・単位・座標系を確認 | 原典ごとに検証した値または区分。[受入条件](docs/hazard-indicators.md)を参照 |

数値は指定の刻みで丸めてRGBに記録し、区分は凡例の色で記録します。変換時はXYZのPNGを作り、配信時は**可逆WebP**にして1レイヤー1ファイルにまとめます。画素値が変わるとクリック時に別の値や区分を返してしまうため、全タイルでPNGとWebPの座標・RGBAを照合します。

## 公開デモ

現在のデモは3地域の**洪水8レイヤー**です。表のリンクで地図を開き、地点をクリックしてください。色で浸水の程度を見たいときは「区分」、丸めた値を知りたいときは「数値」を選びます。照会には最大ズームの画素を使います。

[ビューワの操作方法](docs/usage.md#レイヤーと地点の操作)では、地域・指標の検索、複数レイヤーの重ね合わせ、地図の共有方法を紹介しています。

| 地域 | 浸水深 | 浸水継続時間 |
|---|---|---|
| 名古屋市 | [区分](https://shiwaku.github.io/hazardmap-tile-pipeline/?layer=nagoya-depth-palette)・[数値（m）](https://shiwaku.github.io/hazardmap-tile-pipeline/?layer=nagoya-depth-numeric) | [区分](https://shiwaku.github.io/hazardmap-tile-pipeline/?layer=nagoya-duration-palette)・[数値（分、推定）](https://shiwaku.github.io/hazardmap-tile-pipeline/?layer=nagoya-duration-numeric) |
| 石川県・犀川 | [区分](https://shiwaku.github.io/hazardmap-tile-pipeline/?layer=ishikawa-saigawa-palette)・[数値（m）](https://shiwaku.github.io/hazardmap-tile-pipeline/?layer=ishikawa-saigawa-numeric) | — |
| 高知県・宇治川 | [区分](https://shiwaku.github.io/hazardmap-tile-pipeline/?layer=ksj-flood-ujigawa) | [区分](https://shiwaku.github.io/hazardmap-tile-pipeline/?layer=ksj-duration-ujigawa) |

名古屋市の継続時間は配布属性に単位の明記がないため、[市の公式図と照合して分と推定](docs/validation.md#単位と公開範囲)しています。
宇治川の元データは区分コードのみで、実際の深さや時間は復元できません。
犀川の数値は1 cm刻みに丸めています。境界付近では[元の値で決めた区分と異なる](docs/validation.md#数値と区分の全ズーム比較)ことがあります。

## 準備

Bash 4 以上を使い、リポジトリのルートから実行します。Conda で環境を作成する例です。

```bash
conda create -n hazard-tiles --override-channels -c conda-forge \
  python=3.12 gdal=3.13.4 libgdal-core=3.13.4 numpy pillow pip
conda activate hazard-tiles
python -m pip install pmtiles==3.8.1
```

## サンプルを変換する

石川県犀川の公開シェープファイルを使い、標準入力を試します。初回はZIPを取得します。最初の3行で、タイルを作る前に入力だけを検査できます。

```bash
conf=config/validation/ishikawa-saigawa-mm.conf.example
./scripts/00_fetch_data.sh "$conf"
./scripts/01_inspect.sh "$conf"
```

`output/ishikawa-saigawa-mm/inspect/report.md` で原典・単位・格子・件数を確認し、同じ設定で変換と照合に進みます。

```bash
./scripts/run_pipeline.sh "$conf" --from 2
python3 tools/validate_tiles.py output/ishikawa-saigawa-mm/tiles
python3 tests/check_hazard_samples.py --mlit
```

検証用の浸水深は **1 mm刻み** です。最後のコマンドは一時的にPMTilesを作り、元のメッシュ中心と値を照合します。[実測結果と限界](docs/validation.md#標準入力の検証)を確認できます。少量で試す場合は[1メッシュのCSV例](docs/mlit.md#1メッシュで試す)を使えます。

## 手元の標準データを変換する

[公開データを配置](data/README.md)し、[設定例](config/mlit.conf.example)を `config/mlit.conf` にコピーします。`SRC_DIR` に入力フォルダを、`MLIT_FILE` にそこからの相対パスを指定します。洪水の最大包絡の例では `HAZARD_TYPE="洪水"`、`MLIT_FILE="MAXALL/MAXALL_CSV/MAXALL.CSV"` を指定します。

```bash
./scripts/run_pipeline.sh config/mlit.conf
```

メッシュコードと四隅を全件照合し、重複や位置の不一致があれば停止します。合格すると `output/<DATASET_ID>/tiles/` にPNG、`tiles.json`、区分の場合は `legend.json` ができます。入力や設定を変えたら検査からやり直してください。

## PMTilesを作成して地図で見る

Node.js 22 と npm を用意し、初回とビューワの変更時に1行目を実行します。

```bash
(cd viewer && npm ci && npm run build)
./scripts/serve.sh
```

`output/` にあるタイルセットを `_site/` にまとめて配信します。[ローカル地図](http://127.0.0.1:8080/)でレイヤーを選び、「この範囲へ」を押して地図をクリックしてください。[PMTilesだけを作成する方法や開発用の表示](docs/usage.md#地図で見る)もあります。

公開用データは手元で生成・検証し、[GitHub Releases](https://github.com/shiwaku/hazard-map-tile-pipeline/releases)に保管します。GitHub Pagesは[設定で固定した版](config/pages-tiles.json)をビューワとともに配信します。元データ、PNGタイル、PMTilesはGit管理外です。[公開と復旧の手順](docs/deployment.md)を参照してください。

## 浸水深と前提降雨を一緒に確認する

同じ「想定最大規模」でも、河川ごとに雨量と降雨継続時間が異なります。浸水深を比べるときは、レイヤーの凡例にある「前提降雨」と公表図を確認してください。

| 対象 | 公表図に記載された降雨 |
|---|---|
| [宇治川](https://www.pref.kochi.lg.jp/doc/2019102100196/file_contents/uji01_max.pdf) | 1時間163 mm、24時間1,176 mm |
| [犀川](https://www.pref.ishikawa.lg.jp/kasen/sinsui-m/documents/0101_sai_l2_kuiki.pdf) | 2日間（48時間）860 mm |

降雨の対象面積はどちらの図にも記載がありません。名古屋市の洪水レイヤーには市全域を代表する一つの雨量を設定していません。[前提降雨の設定と検算](docs/usage.md#前提降雨を記録する)も参照してください。

## ライセンス

- タイル生成パイプラインのコードには [Apache License 2.0](LICENSE) が適用されます。
- [ビューワ](viewer/)のコードには [MIT License](viewer/LICENSE) が適用されます。地図スタイルと同梱ライブラリには[各提供元の条件](viewer/public/third-party-notices.txt)があります。
- 原典と生成したタイルの利用・再配布には[データごとの利用条件](data/README.md)を確認してください。

[設計と実装](docs/design.md)
