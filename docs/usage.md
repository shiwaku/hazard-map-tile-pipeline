# 入力の選択から地点照会まで

[環境を準備](../README.md#準備)し、リポジトリのルートからBashで実行します。設定ファイルはBashの `source` で読み込むため、内容を確認してから使ってください。

## 設定例を選ぶ

### 電子化ガイドラインの標準メッシュ

[テンプレート](../config/mlit.conf.example)を `config/mlit.conf` にコピーし、[配布元のデータ](../data/README.md#標準メッシュの配置)を指定します。`HAZARD_TYPE` と `MLIT_FILE` を決めると、指標・単位・数値の刻みが[ファイル別の定義](mlit.md#対象ファイル)から決まります。

| 読みたい指標 | 水害 | ファイル名 | 指定の要点 |
|---|---|---|---|
| 最大包絡の浸水深 | 洪水・内水・高潮・津波 | `MAXALL.CSV`、`MAXALL.SHP` | `VALUE_FIELD=auto`。区分にする場合は `TILE_TYPE=palette` と `RANK_DEF=colors/water-depth-6rank.json` を指定 |
| 浸水深0.5 m以上の継続時間 | 洪水・内水・高潮 | `MAXALL_TIME.CSV` | `auto` で分単位。時間単位の凡例とは組み合わせられません |
| 波源別の浸水開始時間 | 津波 | `CASE001_TIME.CSV` など | `auto` で水面変動発生からの分数。`MAXALL_TIME.CSV` では最大浸水深になります |
| 浸水頻度 | 洪水 | `RISKMAP_ALL.CSV` など | `RANK_DEF=colors/mlit-flood-frequency.json` を指定。数値出力は不可 |

`MLIT_FILE` にはファイル名を含む相対パスを書きます。新しい入力は[検査から実行](#自動判定を確認する)してください。試すだけなら[1件のCSV](mlit.md#1メッシュで試す)か[犀川の検証設定](../config/validation/ishikawa-saigawa-mm.conf.example)を使えます。犀川は旧測地系のSHPを1 mm刻みで変換します。[同じ原典から区分を作って比較](validation.md#同じ標準メッシュで数値と区分を比較する)できます。

### 公開デモの8レイヤー

下表は[公開版](../config/pages-tiles.json)の設定です。従来のポリゴン入力を使い、レイヤーごとに出力形式を固定しています。

| 元データ | 出力 | 設定ファイル |
|---|---|---|
| 宇治川の浸水深の区分コード | パレットPNG | [浸水深の6区分](../config/ksj-flood-ujigawa.conf.example) |
| 宇治川の浸水継続時間の区分コード | パレットPNG | [浸水継続時間の7区分](../config/ksj-duration-ujigawa.conf.example) |
| 犀川の浸水深の実数値 | 数値PNG | [0.01 m刻み](../config/ishikawa-saigawa-numeric.conf.example) |
| 同じ犀川の実数値 | パレットPNG | [浸水深の8区分](../config/ishikawa-saigawa-palette.conf.example) |
| 名古屋市の浸水深（5 mメッシュ） | パレットPNG | [浸水深の7区分](../config/nagoya-depth-palette.conf.example) |
| 同じ浸水深の実数値 | 数値PNG | [0.0001 m刻み](../config/nagoya-depth-numeric.conf.example) |
| 名古屋市の浸水継続時間（25 mメッシュ） | パレットPNG | [継続時間の6区分](../config/nagoya-duration-palette.conf.example) |
| 同じ継続時間の実数値 | 数値PNG | [0.01分刻み（単位は推定）](../config/nagoya-duration-numeric.conf.example) |

小さな例として、国土数値情報 A31a の宇治川の浸水深を変換します。

```bash
conf=config/ksj-flood-ujigawa.conf.example
./scripts/00_fetch_data.sh "$conf"
./scripts/run_pipeline.sh "$conf"
python3 tools/validate_tiles.py output/ksj-flood-ujigawa/tiles
```

取得処理は `FETCH_URL` のある設定でだけ実行します。`run_pipeline.sh` は展開済みのデータを使ってStep 1〜5を進めます。ほかのレイヤーでは `conf` と検査対象のIDを変更します。

## 手元のデータに合わせる

同じ条件で数値と区分を作る場合も `DATASET_ID` を分けます。`output/<DATASET_ID>/` に検査結果と生成物がまとまります。既定では再実行時に同じIDのタイルを作り直します。

### 従来のポリゴン入力

国土数値情報などの別仕様や自治体ごとの属性には[ポリゴン用テンプレート](../config/sample.conf.example)を使います。`MLIT_FILE` を空にするとこちらの処理になります。

- `SRC_DIR` 配下を再帰的に探します。`SRC_PATTERN` で名前を絞り、想定規模、指標、単位の異なるファイルが混ざらないようにします。`MAXALL` だけを指定すると `MAXALL_TIME` も含まれ得ます。
- 対象はシェープファイル、GeoJSON、FlatGeobufなどのポリゴンです。各ファイルの先頭レイヤーを使用します。GeoPackageは[Step 2のSQL](../scripts/02_prepare.sh)から `geometry` として参照できる形状列が必要です。`geom` 列のままのGeoPackageやGMLは、あらかじめ対象レイヤーを対応形式に変換してください。
- `SRC_ENCODING=auto` ではSHPごとに `.cpg` やDBFヘッダの言語ドライバーID（LDID）を確認し、どちらも指定されていなければCP932を仮定します。`inspect/report.md` に文字コードと根拠が出ます。`SRC_ENCODING=UTF-8` などを指定すると、対象の全SHPで同じ文字コードを使います。
- `VALUE_FIELD` で1属性を選びます。有効な値に図形がない場合は、エラーに示されたファイルと地物ID（FID）を確認してください。NULLと区分の透明コードは変換から除外します。
- 境界を共有するだけのポリゴンは処理できます。内部が重なる場合、量・階級では異なる原値があれば停止し、同値の組数を検査レポートに記録します。`category` では同値でも停止します。[原典の採用条件](hazard-indicators.md#変換から照会までの受入条件)に従って重なりを解消するか、レイヤーを分けてください。

Step 2では件数と各地物の面積を検査します。「面積のあるポリゴンが残らない」と表示された場合、`prepared` のFIDは変換後の `work/prepared.gpkg` にある地物の番号です。エラーに示された入力ファイルの形状も確認してください。

| 元の属性 | `VALUE_KIND` | 出力の設定 |
|---|---|---|
| 浸水深や経過時間などの量 | `quantity`（旧名 `depth`） | `numeric` では `NUM_UNIT`、`NUM_FACTOR`、`NUM_OFFSET` で単位・刻み・オフセットを指定。`palette` では原値と同じ単位のしきい値を指定 |
| 順序のある区分コード | `rank` | `palette` とコードを網羅する `RANK_DEF` |
| 順序のない区域区分 | `category` | `palette`、`kind=category` の凡例、災害種別と指標名 |

`TILE_TYPE=auto` では量が数値、コードがパレットです。`NUM_UNIT` は表示用の単位で、値の換算はしません。整数の時間も量として明示します。宇治川の継続時間のコード `1` は「12時間未満」を表し、正確な時間は分かりません。

### 災害種別と指標を指定する

`HAZARD_TYPE` に災害種別、`INDICATOR_NAME` に指標名を指定します。`category` ではこの2項目が必須です。任意で `DATA_VERSION`、`SCENARIO`、`INDICATOR_SOURCE`（根拠のURL）、`TIME_REFERENCE`（時間の起点・条件）も指定できます。

従来のポリゴン入力では、単位は数値なら `NUM_UNIT`、区分なら凡例の `unit` から取得します。単位なしの数値には `NUM_UNIT=""` を指定します。資料に明記された単位は `UNIT_STATUS=documented`、推定した単位は `UNIT_STATUS=inferred` とし、推定の根拠を `DESCRIPTION` に記載します。

設定した情報は検査レポートと、TileJSON・区分の凡例・PMTilesの `indicator` に入ります。量、階級、区域の区別には `indicator.representation` を使います。既存の読み手に合わせて `datapng.value_kind` は `depth` または `rank` のままです。[津波・震度・河岸浸食の設定と検証結果](hazard-indicators.md)も参照してください。

### 名古屋市の浸水継続時間を数値PNGにする

[名古屋市の洪水ハザードマップ](https://data.bodik.jp/dataset/231002_0200030000_35)の継続時間を取得して変換します。
配布属性には単位の明記がないため、[市の公式図との照合](validation.md#名古屋市での検証)に基づき分として扱います。

```bash
conf=config/nagoya-duration-numeric.conf.example
./scripts/00_fetch_data.sh "$conf"
./scripts/run_pipeline.sh "$conf"
```

浸水深と継続時間はどちらも属性名が `max_dur` です。設定例では入力フォルダを指標ごとに分け、同じ指標の2形式で元データを共有します。
[名古屋市の継続時間の凡例](../colors/nagoya-duration.json)は分単位で、12時間の境界には720を指定しています。浸水深・継続時間とも区分は市の公式図に合わせ、配色は独自に設定しています。

## 前提降雨を記録する

対象河川の公表図から降雨継続時間と雨量を転記します。浸水継続時間は水が引くまでの計算結果で、降雨継続時間とは異なります。宇治川の[想定最大規模の図](https://www.pref.kochi.lg.jp/doc/2019102100196/file_contents/uji01_max.pdf)の場合は次の設定です。

```bash
FORCING_SCENARIO="想定最大規模"
FORCING_REGION="⑬四国南部"
FORCING_DURATION_HR=24
FORCING_AREA_KM2="unknown"
FORCING_RAINFALL_MM=1176
FORCING_RAINFALL_1H_MM=163
FORCING_SOURCE="https://www.pref.kochi.lg.jp/doc/2019102100196/file_contents/uji01_max.pdf"
```

- 全項目が空なら前提降雨は記録しません。設定する場合は、1時間雨量の併記を表す `FORCING_RAINFALL_1H_MM` 以外を指定してください。地域名は[降雨表](../data/reference/design_rainfall.csv)の15地域から選びます。先頭の丸数字は省略できます。
- `SCENARIO` と `FORCING_SCENARIO` の一方が計画規模、もう一方が想定最大規模なら停止します。空白や「（河川別）」などの補足を含む表記も照合します。規模を判別できない名称や空欄は推測しません。
- `FORCING_AREA_KM2` は降雨の対象面積（km²）です。図に記載がなければ `unknown` と明示します。浸水した面積や地図の表示面積は使いません。
- Step 1 で[国交省の別添表](https://www.mlit.go.jp/river/shishin_guideline/pdf/shinsuisoutei_honnbun_1507.pdf)と照合します。各時間の面積方向、次に時間方向の順で一次補間し、1 km²未満・1時間未満は表の下限を使います。上限の外には外挿しません。面積不明時は全区分の上限だけと比較します。
- 宇治川の1時間163 mmは四国南部の表の上限160 mmを超えるため、標準エラーと検査レポートに警告が出ます。処理は続き、公表値をそのまま保持します。
- TileJSONとPMTilesのメタデータの `forcing` に `scenario`、`region`、`duration_hr`、`area_km2`（不明時は `null`）、`rainfall_mm`、`source`、併記時は `rainfall_1h_mm` が入ります。地域別の表から採用値を自動入力することはありません。観測値と比較する際は対象面積と継続時間をそろえてください。

## 自動判定を確認する

```bash
conf=config/mlit.conf
./scripts/01_inspect.sh "$conf"
```

`output/<DATASET_ID>/inspect/report.md` で件数、値域、欠損、原典の測地系、格子の間隔、ズームを確認します。標準入力では[コードと四隅の照合結果](mlit.md#検査内容)を確認します。従来の入力の `auto` は次のように動きます。

- **座標系**　`SRC_SRS` は入力に埋め込まれた定義を使います。定義がない場合は配布元の仕様を確認して明示します。
- **属性**　座標・識別子などを除いた数値列が複数なら、候補を見て `VALUE_FIELD` を指定します。既知のMAXALL形式で浸水深とそのランクが併記されているときは浸水深を優先します。文字列コードは意味を確かめ、一意に対応する数値列に変換してから指定します。
- **値の種別**　先頭20万件までの標本で0〜32の整数が32種類以下なら区分コードと推定します。属性名と値の種類数だけでは指標の意味は決まりません。全件検査で未定義コード、凡例の範囲外、数値PNGの表現範囲外を検出した場合は処理を止めます。
- **格子**　`RASTER_GRID=auto` はメートル単位の投影格子の原点と間隔を保ちます。`MESH_SIZE=auto` で判定できない場合は、一辺の長さをメートル単位で指定します。手動指定すると、元の区画と画素が一対一に対応する保証はありません。
- **ズーム**　最小は9、最大はメッシュに近い解像度のズームに3を足した値で、上限は18です。`MIN_ZOOM` と `MAX_ZOOM` で変更できます。

### 検査後と再実行

| 状況 | 実行方法 |
|---|---|
| 検査直後に同じ入力・設定でタイルまで作る | `./scripts/run_pipeline.sh "$conf" --from 2` |
| [途中の結果](design.md#処理の流れ)を確認する | 例として `./scripts/run_pipeline.sh "$conf" --to 3` でラスタライズまで実行 |
| 版・原典・指標・格子・ズーム・凡例・係数・オフセット・単位を変えた | `./scripts/run_pipeline.sh "$conf"` で検査から再実行 |
| タイル生成中に中断し、入力と設定が同一 | 設定で一時的に `RESUME=true` とし、`--from 4` で再開。その後は既定の `false` に戻す |

[再開用の記録](design.md#検査から再開するときの情報)は `output/<ID>/inspect/pipeline.json` にあります。記録のない旧版の出力から再開する場合は、一度Step 1から実行してください。途中から実行するときにも原典を同じ場所に残します。標準入力のStep 2は検査時の `inspect/mlit.gpkg` を使いますが、元のCSVやSHPを同じパスで差し替えた場合も停止します。

- `RESUME=true` で既存PNGを引き継ぐのは、同じ条件でStep 4から再開したときです。Step 1〜3からやり直すと全タイルを作り直します。
- 表示名、説明、出典表記、タイルURLだけを変更する場合は `./scripts/run_pipeline.sh "$conf" --from 5` を使えます。タイル生成が未完了の場合や生成後にPNGが変わった場合はStep 4からやり直します。

## 地図で見る

[実行環境](../README.md#準備)に加えて Node.js 22 と npm を用意します。初回とビューワ変更時にビルドします。

```bash
(cd viewer && npm ci && npm run build)
./scripts/serve.sh
```

[ローカル地図](http://127.0.0.1:8080/)で地域名や河川名を検索し、候補を選んで地図をクリックします。別のポートを使う場合は `./scripts/serve.sh 9000` のように指定します。

| 目的 | コマンド |
|---|---|
| XYZのまま[開発用の地図](http://localhost:8000/)を表示 | `(cd viewer && npm run dev)` |
| PMTilesとデータセット一覧だけを作成 | `python3 tools/pack_pmtiles.py output _site` |
| すでにビューワを含む `_site/` を再表示 | `(cd viewer && npm run preview -- --outDir ../_site --port 8080)` |

`serve.sh` は `_site/` にビューワ、`datasets.json`、`<DATASET_ID>.pmtiles` を作り直します。生成物専用の場所として使ってください。`output/` の検証用レイヤーもローカル一覧に入ります。[公開デモの収録対象](deployment.md)は別途指定します。

URLに `?layer=データセットID` を付けると、指定したレイヤーだけを表示して開けます。ローカルで名古屋市の[浸水深](http://127.0.0.1:8080/?layer=nagoya-depth-palette)・[浸水継続時間](http://127.0.0.1:8080/?layer=nagoya-duration-palette)を開くには、対応するタイルを先に生成してください。指定がない場合や該当するIDがない場合は先頭のレイヤーを表示します。

### レイヤーと地点の操作

- 検索欄に「名古屋 浸水深 区分」などと入力し、候補を選ぶとその1層を表示して対象地域に移動します。`/` で検索欄に移り、矢印キーと Enter でも選べます。
- 複数のレイヤーを重ねるには、一覧でチェックを入れ、地域ごとの「この範囲へ」を押します。スマートフォンでは画面下の「レイヤー」で一覧を開き、「地図を見る」で閉じます。
- 各行の情報ボタンか「凡例・設定」（スマートフォンでは「凡例」）で、不透明度、色の意味、指標の単位、出典を確認できます。前提降雨の記録がある場合は同じ画面で確認できます。
- 同じ指標・条件の区分と数値が両方あるときは、1層だけ表示すると、地図の位置を保ったまま「区分で見る」「数値で見る」で切り替えられます。
- 地図上の地点を選ぶと、最前面から順に値がある最初のレイヤーの結果を表示します。「画素とタイルの情報」で復号の根拠を確認でき、「座標をコピー」で緯度、経度の順にコピーできます。

選択したIDはURLの `layer` に、地図の位置は `#ズーム/緯度/経度` に反映されます。複数選ぶと `?layer=ID1&layer=ID2` の形で共有できます。表示の重なり順は `datasets.json` の順で、後のレイヤーほど手前です。全解除した状態で再読み込みすると先頭のレイヤーに戻ります。

値の照会には表示倍率にかかわらず最大ズームの画素を使います。縮小表示の色と異なる場合や、境界付近で画素中心が隣の区画に入る場合があります。
数値レイヤーではRGBに値を符号化しているため、表示色は浸水の程度を表しません。
