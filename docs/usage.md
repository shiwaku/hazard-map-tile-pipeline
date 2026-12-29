# データ別の設定例と操作方法

[実行手順](../README.md)で準備した環境を使います。コマンドはリポジトリのルートから実行してください。

## 設定例を選ぶ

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

例えば犀川の 2.34 m の地点では、数値PNGで「2.34 m」、パレットPNGで「1.0 m以上3.0 m未満」を読み取れます。
宇治川の継続時間のコード `1` は「12時間未満」を表します。コードだけから実際の時間は求められません。

サンプルを切り替えるには、[実行手順](../README.md#サンプルを変換する)の `conf` に上のファイルのパスを指定します。
両形式を作るときは、出力を上書きしないよう `DATASET_ID` を分けます。

## 手元のデータに合わせる

[設定テンプレート](../config/sample.conf.example)のコピーを編集します。[入力フォルダ](../data/README.md)は指標ごとに分けます。

| 項目 | 設定の目安 |
|---|---|
| `SRC_DIR` / `SRC_PATTERN` | 入力フォルダと、対象ファイル名に含まれる文字列。空欄のパターンは対象形式の全ファイルに一致 |
| `DATASET_ID` | 出力先 `output/<id>/` の名前。同じ名前で再実行すると既定ではタイルを作り直す |
| `DATASET_NAME` | ビューワでの表示名。省略時は `DATASET_ID` を表示 |
| `VALUE_FIELD` | 読み取る属性名。複数の数値列があるときは明示する |
| `VALUE_KIND` | 区分コードなら `rank`、時間を含む実数値なら `depth`。小さな整数の実測値は `depth` を明示する |
| `TILE_TYPE` | `auto` では `rank` が `palette`、`depth` が `numeric`。実数値を色分けする場合は `palette` |
| `RANK_DEF` | [凡例のJSON](../colors/)。コードの意味と、実数値のしきい値の単位を原本に合わせる |
| `NUM_UNIT` / `NUM_FACTOR` / `NUM_OFFSET` | 数値PNGの単位、刻み幅、オフセット。単位の表記を変えても数値は換算されない |
| `ATTRIBUTION` | 配信時に示すデータの出典。生成した `tiles.json` に記録される |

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

## 自動判定を確認する

新しい入力で属性やメッシュの判定を先に見たい場合は、次のコマンドで検査だけを実行します。

```bash
./scripts/01_inspect.sh config/sample.conf
```

`output/sample/inspect/report.md` に属性名・座標系・メッシュ間隔・ズーム範囲と判定根拠が出ます。
`auto` では次の規則を使います。

- **座標系**　`SRC_SRS` は入力に埋め込まれた定義を使います。定義がない場合は配布元の仕様を確認して明示します。
- **属性**　既知の名前を優先し、該当しなければ候補の中から値が変化する数値列を選びます。0〜32の整数が32種類以下なら区分コードと推定します。
- **格子**　`RASTER_GRID=auto` はメートル単位の投影格子の原点と間隔を保ちます。`MESH_SIZE=auto` で判定できない場合は、一辺の長さをメートル単位で指定します。手動指定すると、元の区画と画素が一対一に対応する保証はありません。
- **ズーム**　最小は9、最大はメッシュに近い解像度のズームに3を足した値で、上限は18です。`MIN_ZOOM` と `MAX_ZOOM` で変更できます。

設定を変えずに検査後の処理へ進む場合は `./scripts/run_pipeline.sh config/sample.conf --from 2` を実行します。
`--to` で終了ステップも指定できます。[ステップ一覧](design.md#処理の流れ)を参照してください。

旧版から更新した場合や、入力・格子・ズーム・係数・凡例を変えた場合は、`--from` を外して最初から実行します。
`RESUME=true` は、同じ入力と設定で中断したタイル生成を再開するときだけ指定します。

## 地図で見る

[実行環境](../README.md#準備)に加えて Node.js 22 と npm を用意します。初回とビューワ変更時にビルドします。

```bash
(cd viewer && npm ci && npm run build)
./scripts/serve.sh
```

[ローカル地図](http://127.0.0.1:8080/)でレイヤーを選んで「この範囲へ」を押し、地図をクリックします。
`serve.sh` は `output/` の各タイルセットを可逆WebPのPMTilesにまとめ、全画素を元PNGと照合してから配信します。別のポートを使う場合は `./scripts/serve.sh 9000` のように指定します。

- 変換せずに作成済みの `_site/` を再表示するには `(cd viewer && npm run preview -- --outDir ../_site --port 8080)` を実行します。
- 変換前のXYZタイルを確認するには `(cd viewer && npm run dev)` で[開発用の地図](http://localhost:8000/)を開きます。
- PMTilesだけを作成する場合は `python3 tools/pack_pmtiles.py output _site` を実行します。`_site/<DATASET_ID>.pmtiles` と `_site/datasets.json` が生成されます。

URLに `?layer=データセットID` を付けると、指定したレイヤーだけを表示して開けます。ローカルで名古屋市の[浸水深](http://127.0.0.1:8080/?layer=nagoya-depth-palette)・[浸水継続時間](http://127.0.0.1:8080/?layer=nagoya-duration-palette)を開くには、対応するタイルを先に生成してください。指定がない場合や該当するIDがない場合は先頭のレイヤーを表示します。

画面で名古屋市を選ぶには、「全OFF」を押してから「名古屋市 浸水深（区分）」または「名古屋市 浸水継続時間（区分）」を有効にし、「この範囲へ」を押します。地点の数値を調べるときは同じ指標の「（m）」または「（分・推定）」に切り替えてください。

値の照会には表示倍率にかかわらず最大ズームの画素を使います。縮小表示の色と異なる場合や、境界付近で画素中心が隣の区画に入る場合があります。
数値レイヤーではRGBに値を符号化しているため、表示色は浸水の程度を表しません。
