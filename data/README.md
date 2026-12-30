# 入力データと出典

[実行手順](../README.md)　[設定例](../docs/usage.md)

`data/` には公開データだけを置きます。業務で受領したデータは置かないでください。
入力ファイルや取得したZIPはGitの管理対象外です。

```text
data/
├── _zip/                 取得したZIPのキャッシュ
├── reference/            検算用の地域別降雨表（CSVをGitで管理）
└── sample/               SRC_DIR に指定する入力先
    ├── sample.shp
    ├── sample.shx
    ├── sample.dbf
    └── sample.prj
```

GeoJSON、GeoPackage、FlatGeobufのポリゴンも使えます。
1つの設定で扱うファイルは、同じ指標、単位、座標系、格子にそろえます。
同じフォルダに異なる指標がある場合は、設定ごとに `SRC_PATTERN` でファイルを絞り込んでください。

## サンプルと検証データ

| 用途 | 配布元とデータ | 利用条件・出典 |
|---|---|---|
| 宇治川の浸水深・浸水継続時間・河岸浸食（検証用） | 国土交通省 [国土数値情報 A31a（2025年度）](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-A31a-2025.html) | CC BY 4.0 |
| 犀川の浸水深 | 石川県 [洪水浸水想定区域図オープンデータ](https://www.pref.ishikawa.lg.jp/kasen/sinsui-m/opendata.html) | サンプルでは石川県を出典として記載。再配布時は県の利用条件を確認 |
| 名古屋市の浸水深・浸水継続時間 | 名古屋市 [洪水ハザードマップ](https://data.bodik.jp/dataset/231002_0200030000_35)（令和7年8月時点） | CC BY 4.0。加工してタイルを生成。継続時間は[分と推定](../docs/validation.md#単位と公開範囲) |
| 津波の浸水開始時間・震度・液状化の属性調査 | 名古屋市 [津波](https://data.bodik.jp/dataset/231002_0200030000_32)・[地震](https://data.bodik.jp/dataset/231002_0200030000_31)（令和7年8月時点） | CC BY 4.0。加工して[ローカル検証](../docs/hazard-indicators.md)に使用 |

[公開デモ](https://shiwaku.github.io/hazard-map-tile-pipeline/)用の設定は宇治川・犀川・名古屋市の計8レイヤーです。
`scripts/00_fetch_data.sh` は設定の `FETCH_URL` からZIPを取得し、同じファイル名のキャッシュがあれば再利用します。

[Apache License 2.0](../LICENSE) はパイプラインのコードに適用されます。元データは配布元の利用条件に従います。
タイルを配信する場合は、元データの出典や加工した旨を設定の `ATTRIBUTION` に記入してください。`tiles.json` の `attribution` に反映されます。

## 検算用の地域別降雨表

[design_rainfall.csv](reference/design_rainfall.csv) は国土交通省 水管理・国土保全局「[浸水想定（洪水、内水）の作成等のための想定最大外力の設定手法](https://www.mlit.go.jp/river/shishin_guideline/pdf/shinsuisoutei_honnbun_1507.pdf)」（平成27年7月）別添表1〜15を抽出・整形したものです。地域番号・地域名・継続時間（時間）・面積（km²）・雨量（mm）の5列で、15地域、8種類の継続時間、計2,184行です。面積区分は地域によって16〜19行あり、同じ地域でも継続時間によって境界が異なります。

再生成する場合に限り `pdfplumber` が必要です。リポジトリのルートから次を実行します。

```bash
python3 -m pip install pdfplumber
python3 tools/fetch_design_rainfall.py
```

手元にある原本には `--pdf ファイル名`、別ファイルへの出力には `-o 出力先.csv` を指定します。見出し、地域・時間ごとの行数、面積の昇順、雨量の非増加を検査した後に書き出します。個別のレイヤーには[公表図の採用値](../docs/usage.md#前提降雨を記録する)を設定します。

## その他の取得元

- [国土数値情報ダウンロードサイト](https://nlftp.mlit.go.jp/ksj/)
- [ハザードマップポータルサイトのオープンデータ](https://disaportal.gsi.go.jp/hazardmapportal/hazardmap/copyright/opendata.html)
- [G空間情報センター](https://www.geospatial.jp/)
- [東京都の浸水予想区域図](https://catalog.data.metro.tokyo.lg.jp/dataset/t000014d0000000029)
- [福島県の津波浸水想定](https://www.pref.fukushima.lg.jp/sec/41045a/tsunami-shinsuisoutei.html)
