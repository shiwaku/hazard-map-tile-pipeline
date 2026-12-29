# データ別の設定例と操作方法

[実行手順](../README.md)で準備した環境を使います。コマンドはリポジトリのルートから実行してください。

## 設定例を選ぶ

| 元データ | 出力 | 設定ファイル |
|---|---|---|
| 宇治川の浸水深の区分コード | パレットPNG | [浸水深の6区分](../config/ksj-flood-ujigawa.conf.example) |
| 宇治川の浸水継続時間の区分コード | パレットPNG | [浸水継続時間の7区分](../config/ksj-duration-ujigawa.conf.example) |
| 犀川の浸水深の実数値 | 数値PNG | [0.01 m刻み](../config/ishikawa-saigawa-numeric.conf.example) |
| 同じ犀川の実数値 | パレットPNG | [浸水深の8区分](../config/ishikawa-saigawa-palette.conf.example) |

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
| `VALUE_FIELD` | 読み取る属性名。複数の数値列があるときは明示する |
| `VALUE_KIND` | 区分コードなら `rank`、時間を含む実数値なら `depth`。小さな整数の実測値は `depth` を明示する |
| `TILE_TYPE` | `auto` では `rank` が `palette`、`depth` が `numeric`。実数値を色分けする場合は `palette` |
| `RANK_DEF` | [凡例のJSON](../colors/)。コードの意味と、実数値のしきい値の単位を原本に合わせる |
| `NUM_UNIT` / `NUM_FACTOR` / `NUM_OFFSET` | 数値PNGの単位、刻み幅、オフセット。単位の表記を変えても数値は換算されない |
| `ATTRIBUTION` | 配信時に示すデータの出典。生成した `tiles.json` に記録される |

### 名古屋市の浸水継続時間を数値PNGにする

[名古屋市の洪水ハザードマップ](https://data.bodik.jp/dataset/231002_0200030000_35)から浸水継続時間のシェープファイル一式を取得し、`data/nagoya-duration/` に展開します。
市の配布属性に単位の明記はありません。ここでは[市の公式図との照合](validation.md#名古屋市での検証)に基づき、分として扱います。

`config/nagoya-duration.conf` に次の内容を保存します。

```bash
DATASET_ID="nagoya-duration"
SRC_DIR="data/nagoya-duration"
VALUE_FIELD="max_dur"
VALUE_KIND="depth"
TILE_TYPE="numeric"
RASTER_GRID="auto"
MESH_SIZE="auto"
UPSCALE=2
NUM_FACTOR=0.01
NUM_OFFSET=0
NUM_UNIT="min"
ATTRIBUTION="名古屋市 洪水ハザードマップ（令和7年8月時点） https://data.bodik.jp/dataset/231002_0200030000_35 CC BY 4.0 を加工"
```

```bash
./scripts/run_pipeline.sh config/nagoya-duration.conf
```

浸水深も属性名は `max_dur` です。入力先と出力先を分け、浸水深には `NUM_UNIT="m"` と `NUM_FACTOR=0.0001` を使います。
継続時間を色分けする場合は、分に合わせたしきい値を用意します。例えば12時間の境界は720分です。[同梱の継続時間の凡例](../colors/flood-duration-7rank.json)は時間単位です。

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

ローカルでビューワを使う場合は Node.js 22 と npm を用意します。初回とビューワ変更時にビルドします。

```bash
(cd viewer && npm ci && npm run build)
./scripts/serve.sh
```

[ローカル地図](http://localhost:8080/)でレイヤーを選んで「この範囲へ」を押し、地図をクリックします。
`serve.sh` は `output/` 以下の全タイルセットを表示します。別のポートを使う場合は `./scripts/serve.sh 9000` のように指定します。

値の照会には表示倍率にかかわらず最大ズームの画素を使います。縮小表示の色と異なる場合や、境界付近で画素中心が隣の区画に入る場合があります。
数値PNGのRGBは値の符号化に使うため、区分を色で確認するにはパレットPNGを選びます。
