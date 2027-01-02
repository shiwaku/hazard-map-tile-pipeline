# 入力データの配置と出典

`data/` には公開データと再現用の合成データを置きます。業務で受領したデータ・顧客提供のファイルは置かないでください。Gitで管理するデータは[降雨の検算表](reference/design_rainfall.csv)だけです。元データ、ZIP、作業用の設定はローカルに残ります。

## 標準メッシュの配置

[電子化ガイドラインの対象ファイル](../docs/mlit.md#対象ファイル)を選びます。河川・水系、想定規模、版、ケース、解析用か公表用かを特定できるように、配布元の構成を保ってください。以下は `SRC_DIR="data/mlit"` としたときの例です。すべての形式をそろえる必要はありません。

```text
data/mlit/
├── METADATA.CSV                 同梱されている場合
└── MAXALL/
    ├── MAXALL_CSV/
    │   ├── MAXALL.CSV
    │   └── MAXALL_TIME.CSV
    └── MAXALL_SHAPE/
        ├── MAXALL.SHP
        ├── MAXALL.SHX
        ├── MAXALL.DBF
        └── MAXALL.PRJ
```

| 読み込みたい内容 | `MLIT_FILE` の例 |
|---|---|
| 最大包絡の浸水深（CSV） | `MAXALL/MAXALL_CSV/MAXALL.CSV` |
| 最大包絡の浸水深（SHP） | `MAXALL/MAXALL_SHAPE/MAXALL.SHP` |
| 同じ対象の分割版（末尾が6桁または8桁） | `MAXALL/MAXALL_SHAPE/MAXALL_*.SHP` |
| 洪水の浸水継続時間 | `MAXALL/MAXALL_CSV/MAXALL_TIME.CSV` |

- 単独のSHPを配布している場合は、たとえば `MLIT_FILE="MAXALL.SHP"` と指定します。`.shx`、`.dbf`、`.prj` や配布されている `.cpg` も同じ場所に置きます。
- 配布元の `METADATA.CSV` は対象ファイルのフォルダから `SRC_DIR` までの親階層を順に探します。同梱されている場合はその位置を保ちます。省略時の測地系と[検査範囲](../docs/mlit.md#検査内容)はレポートで確認してください。
- `MAXALL_*.SHP` は同じ分割方法の一式を読む指定です。2次メッシュ分割版と3次メッシュ分割版、または異なる版のファイルを混ぜないでください。全域版との重複登録を避けます。

## 国土数値情報・自治体独自のポリゴン

[従来の設定](../config/sample.conf.example)では `MLIT_FILE` を空にし、`SRC_DIR` と必要に応じて `SRC_PATTERN` で対象を絞ります。1設定内の指標・単位・座標系・格子をそろえます。複数のレイヤーを含む資料は対象のポリゴンを取り出し、[属性名と値の意味](../docs/usage.md#手元のデータに合わせる)を確認します。

```text
data/
├── _zip/                  取得したZIPのキャッシュ
├── reference/             検算用の地域別降雨表
├── ishikawa-saigawa/      石川県の原典。公開用と1 mm検証用で共有
└── sample/                独自のポリゴンの例
    ├── sample.shp
    ├── sample.shx
    ├── sample.dbf
    └── sample.prj
```

## サンプルと検証データ

[サンプル設定一覧](../docs/usage.md#設定例を選ぶ)から選び、`FETCH_URL` のある設定だけ `./scripts/00_fetch_data.sh "$conf"` で取得できます。同名ZIPは再利用します。配布元の更新を確認して再取得する場合は、第2引数に `--force` を付け、展開先に旧版が混在しないことを確かめてください。

| 用途 | 配布元とデータ | 利用条件・出典 |
|---|---|---|
| 宇治川の浸水深・浸水継続時間・河岸浸食（検証用） | 国土交通省 [国土数値情報 A31a（2025年度）](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-A31a-2025.html) | CC BY 4.0 |
| 犀川の浸水深 | 石川県 [洪水浸水想定区域図オープンデータ](https://www.pref.ishikawa.lg.jp/kasen/sinsui-m/opendata.html) | サンプルでは石川県を出典として記載。再配布時は県の利用条件を確認 |
| 名古屋市の浸水深・浸水継続時間 | 名古屋市 [洪水ハザードマップ](https://data.bodik.jp/dataset/231002_0200030000_35)（令和7年8月時点） | CC BY 4.0。加工してタイルを生成。継続時間は[分と推定](../docs/validation.md#単位と公開範囲) |
| 津波の浸水開始時間・震度・液状化の属性調査 | 名古屋市 [津波](https://data.bodik.jp/dataset/231002_0200030000_32)・[地震](https://data.bodik.jp/dataset/231002_0200030000_31)（令和7年8月時点） | CC BY 4.0。加工して[ローカル検証](../docs/hazard-indicators.md)に使用 |

[公開デモ](https://shiwaku.github.io/hazardmap-tile-pipeline/)の収録対象は[公開設定](../config/pages-tiles.json)にある洪水8レイヤーです。`config/validation/` の設定で生成したものはローカル検証用です。加工したタイルを再配布する前に、配布元の条件を確認してください。

パイプラインのコードは [Apache License 2.0](../LICENSE)、ビューワのコードは [MIT License](../viewer/LICENSE) です。元データや加工したタイルには、各配布元の利用条件が適用されます。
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

次のサイトは資料を探すための入口です。ダウンロードしたデータの仕様・指標・利用条件は個別に確認してください。

- [国土数値情報ダウンロードサイト](https://nlftp.mlit.go.jp/ksj/)
- [ハザードマップポータルサイトのオープンデータ](https://disaportal.gsi.go.jp/hazardmapportal/hazardmap/copyright/opendata.html)
- [G空間情報センター](https://www.geospatial.jp/)
- [東京都の浸水予想区域図](https://catalog.data.metro.tokyo.lg.jp/dataset/t000014d0000000029)
- [福島県の津波浸水想定](https://www.pref.fukushima.lg.jp/sec/41045a/tsunami-shinsuisoutei.html)
