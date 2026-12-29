# hazard-map-tile-pipeline

ハザードマップ系データから、**パレットPNGタイル**と**数値PNGタイル**を自動生成するパイプライン。
シェープファイルや GeoJSON などのポリゴンを入力し、産総研「グリッドPNGタイル」仕様に沿った XYZ タイルとメタデータを出力する。

[公開デモを開く](https://shiwaku.github.io/hazard-map-tile-pipeline/) · [使い方](#使い方) · [名古屋市での検証](#名古屋市での検証) · [設定例](config/)

## 対応するデータと出力形式

**浸水深と浸水継続時間は実データで検証済み。**
同じ指標でも、元データが区分コードを持つか、実数値を持つかで、選べる出力形式が変わる。
震度、津波の浸水開始時間、液状化などへの拡張は [Issue #8](https://github.com/shiwaku/hazard-map-tile-pipeline/issues/8) で要件を整理している。

| 元の属性値 | パレットPNG（色から区分を読む） | 数値PNG（RGBから値を読む） |
|---|---|---|
| 区分コード（`rank`） | コードに対応する色を付ける | 元の実数値を復元できないため指定不可 |
| 実数値（`depth`） | しきい値で区分して色を付ける | 指定した単位と精度で符号化する |

例えば浸水深が 2.34 m の場合、[浸水深の8区分](colors/water-depth-8rank.json)で作ったパレットPNGからは「1.0 m以上3.0 m未満」、数値PNGからは「2.34 m」を読み取れる。
両形式が必要な場合は、同じ入力に対して `DATASET_ID` と出力設定を分けて実行する。

- `VALUE_KIND=depth` は浸水継続時間を含む実数値用の設定名。`TILE_TYPE=auto` は `rank` なら `palette`、`depth` なら `numeric` を選ぶ。
- パレットPNGには配色と区分を定義した `RANK_DEF`、数値PNGには単位 `NUM_UNIT`、刻み幅 `NUM_FACTOR`、オフセット `NUM_OFFSET` を指定する。
- 属性名や値の分布だけでは指標の意味と単位を確定できない。[設定テンプレート](config/sample.conf.example)と検査結果 `output/<id>/inspect/report.md` を元データの仕様と照合する。

## 名古屋市での検証

[名古屋市の洪水ハザードマップ](https://data.bodik.jp/dataset/231002_0200030000_35)（令和7年8月時点、CC BY 4.0）を加工し、市全域で元のメッシュと生成物を照合した。
**元の座標系（EPSG:2449）を保つことで、元の1メッシュとラスタライズ直後の1画素の四隅が一致した。**
GDAL 3.13.4、`RASTER_GRID=auto`、`MESH_SIZE=auto` で確認した。

| 確認項目 | 浸水深 | 浸水継続時間 |
|---|---:|---:|
| 元メッシュとラスタの1画素 | 5 m × 5 m | 25 m × 25 m |
| 照合したメッシュ数 | 15,831,785 | 974,880 |
| 四隅の位置ずれ | 0 m | 0 m |
| 数値PNGの刻み幅 | 0.0001 m | 0.01分 |
| 出力ズームレベル | 9〜18 | 9〜15 |
| 最大ズームでの数値・区分・透過の不一致 | 0 件 | 0 件 |
| 生成枚数（各形式） | 39,318 枚 | 1,509 枚 |

**名古屋市のデータでは既定の2倍で十分だった。** 同じラスタから縦横を2倍と20倍に拡大し、両形式・全ズームのPNGを比較したところ、81,654組すべてのファイルがバイト単位で一致した。
拡大前にメッシュの位置がずれていると、倍率を上げてもずれは残る。

- **単位**　名古屋市の配布ファイルでは、どちらも属性名が `max_dur`。継続時間の単位は属性に明記がなく、市の公式図と照合して「分」と判断した。分の値を分類する際はしきい値も分に合わせる。同梱の[時間単位の凡例](colors/flood-duration-7rank.json)をそのまま使うと誤った区分になる。
- **位置**　最終的なXYZタイルでは、各画素の中心が入る元メッシュを基準に照合した。メッシュの境界付近では、クリック位置と画素中心が別のメッシュに入る場合がある。
- **公開範囲**　公開デモは宇治川と犀川の4構成。名古屋市の原本と生成タイルはリポジトリと公開デモに含めていない。

[全件照合の手順と結果（#7）](https://github.com/shiwaku/hazard-map-tile-pipeline/issues/7) · [2倍と20倍の比較（#9）](https://github.com/shiwaku/hazard-map-tile-pipeline/issues/9) · [格子の修正（#10）](https://github.com/shiwaku/hazard-map-tile-pipeline/pull/10)

## 必要なもの

| ツール | 用途 | 確認 |
|--------|------|------|
| GDAL 3.13.4（`ogr2ogr` / `gdal_rasterize` / `gdalwarp` / `gdaldem` / `gdal raster tile`） | 全ステップ | `gdal --version` |
| Python 3.12 ＋ 同じ版の GDAL バインディング（`osgeo`） | 検査・符号化 | `python3 -c "from osgeo import gdal"` |
| numpy | 数値PNGの符号化 | `python3 -c "import numpy"` |
| Pillow | タイル検証（`validate_tiles.py`）のみ | `python3 -c "import PIL"` |
| bash 4+ | スクリプト実行 | — |
| Node.js 22.6+ ＋ npm | ビューワのビルド・テスト | `node -v` |

タイル生成だけならブラウザ用のビューワは不要で、Node.js も要らない。

CI と同じ GDAL を使うには、次の環境を作成する。

```bash
conda create -n hazard-tiles --override-channels -c conda-forge \
  python=3.12 gdal=3.13.4 libgdal-core=3.13.4 numpy pillow
conda activate hazard-tiles
gdal --version
python3 -c 'from osgeo import gdal; print(gdal.VersionInfo("RELEASE_NAME"))'
```

## 使い方

### 宇治川のサンプルを変換する

```bash
# 1. 設定を作る
cp config/ksj-flood-ujigawa.conf.example config/ksj-flood-ujigawa.conf

# 2. サンプルデータを取得する（自分のデータを使うなら data/<id>/ に置いて省略）
./scripts/00_fetch_data.sh config/ksj-flood-ujigawa.conf

# 3. まず検査だけ実行して判定内容を確認する
./scripts/01_inspect.sh config/ksj-flood-ujigawa.conf
#    → output/ksj-flood-ujigawa/inspect/report.md

# 4. 通しで実行
./scripts/run_pipeline.sh config/ksj-flood-ujigawa.conf

# 5. 仕様適合を検証
python3 tools/validate_tiles.py output/ksj-flood-ujigawa/tiles

# 6. ローカルで確認（初回だけビューワのビルドが必要）
cd viewer && npm ci && npm run build && cd ..
./scripts/serve.sh                                  # http://localhost:8080/
```

`serve.sh` は `output/` 以下の**全タイルセット**を一覧に出すので、設定ファイルは取らない。
ビューワ開発中は `cd viewer && npm run dev`（http://localhost:8000/）のほうが速い。
`output/` を `/data` として直接読むのでコピーも要らず、パイプラインを回してリロードすれば
新しいタイルセットが一覧に出る。

### 手元のデータを変換する

[設定テンプレート](config/sample.conf.example)を参考に、入力先と出力先、値を読み取る属性を設定する。
次は名古屋市の浸水継続時間を数値PNGにする例。展開したシェープファイル一式を `data/nagoya-duration/` に置き、リポジトリのルートで実行する。

```bash
cat > config/nagoya-duration.conf <<'EOF'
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
EOF

./scripts/01_inspect.sh config/nagoya-duration.conf
# output/nagoya-duration/inspect/report.md で属性と格子を確認してから続行する
./scripts/run_pipeline.sh config/nagoya-duration.conf --from 2
python3 tools/validate_tiles.py output/nagoya-duration/tiles
```

浸水深では `DATASET_ID` と `SRC_DIR` を浸水深用に分け、`NUM_UNIT="m"`、`NUM_FACTOR=0.0001` に変更する。
`NUM_UNIT` は単位の表記に使う。元の数値を分から時間に換算する機能はない。

**旧版からの更新時や入力・格子・ズーム・係数・凡例の変更時は Step 1 から再実行する。**
途中のステップから実行する場合は `--from`、終了位置を指定する場合は `--to` を使う。
`RESUME=true` は、同じ入力と設定で中断したタイル生成を再開するときだけ指定する。

### 回帰テスト

```bash
python3 tests/test_projected_grid.py -v
node --experimental-strip-types --test tests/viewer.test.mjs
```

投影格子のテストでは一時ディレクトリに5 m・25 mの格子を作り、Step 1〜5を実行する。
最大ズームの全画素を、画素中心を元の座標系へ戻して求めた期待値と比較する。
低ズームは子タイルとの対応を検査する。外部データの取得は不要。

## 公開（GitHub Pages）

[公開デモ](https://shiwaku.github.io/hazard-map-tile-pipeline/) では、[GitHub Actions](.github/workflows/pages.yml) が `main` への push ごとに同梱サンプル4構成のタイルを作り直す。
PR ではテスト・タイル生成・仕様検査・ビルドまで実行し、公開は行わない。
公開対象はタイル、メタデータ、ビューワ。`inspect/`（検査レポート）と `work/`（中間ラスタ）は除外する。

```bash
cd viewer && npm ci && npm run build && cd ..
./scripts/build_site.sh              # → _site/（公開されるのと同じ中身）
```

`serve.sh` がローカル確認用に `output/` 直下へビューワを置く（中間ファイルもそのまま
残る）のに対して、`build_site.sh` は公開物だけを別ディレクトリに組み立てる。
Pages はプロジェクトページなので `/hazard-map-tile-pipeline/` 配下に載るが、
ビューワは `base: './'` とタイルの相対URLで動くため、サブパスでもそのまま動く。

CI は国土数値情報（`nlftp.mlit.go.jp`）と石川県サイトから ZIP を取りに行く。
配信元の URL が変わるとビルドが失敗する。
落ちた場合はデプロイされないだけで、前回公開分はそのまま残る。

## パイプラインの構成

```
（Step 0）ZIP を取得して data/<id>/ に展開           00_fetch_data.sh（任意）
  │
data/<id>/  ポリゴン（.shp / .geojson / .json / .gpkg / .fgb）
  │
  ├─ Step 1  01_inspect.sh     検査（属性の型・値の分布・CRS・メッシュ間隔）
  │                            → 値属性・値の種別・タイル種別・メッシュ・最大ZL を決定
  │                            出力: output/<id>/inspect/{inputs.json,report.md}
  │
  ├─ Step 2  02_prepare.sh     前処理（検査で決定した CRS・ジオメトリ妥当化・値の正規化）
  │                            実数値→パレットの場合はここでランクに分類する
  │                            出力: output/<id>/work/prepared.gpkg（列 `_value`）
  │
  ├─ Step 3  03_rasterize.sh   元の解像度でラスタライズ → 最近傍法で拡大（既定2倍）
  │                            出力: output/<id>/work/value.tif → value_hires.tif
  │
  ├─ Step 4  04_make_tiles.sh  パレット着色または数値を RGBA に符号化
  │                            投影格子は XYZ に整列 → gdal raster tile
  │                            出力: output/<id>/tiles/{z}/{x}/{y}.png
  │
  └─ Step 5  05_make_metadata.sh  TileJSONと凡例を生成
                                  出力: output/<id>/tiles/tiles.json
                                        legend.json はパレットPNGのみ

（ビューワ）serve.sh が output/datasets.json を作り、viewer/dist を output/ に配置
```

各ステップは独立して実行でき、`config/<name>.conf` を第 1 引数に取る。
Step 2 以降は `inputs.json` の判定結果だけを読み、判定をやり直さない
（根拠とレポートが食い違うと追えなくなるため）。

## 同梱サンプルでの実行実績

宇治川の2構成では、浸水深と浸水継続時間の区分コードを扱う。
犀川の2構成では、同じ浸水深の実数値から数値PNGとパレットPNGを作る。

| | `ksj-flood-ujigawa` | `ksj-duration-ujigawa` | `ishikawa-saigawa-numeric` | `ishikawa-saigawa-palette` |
|---|---|---|---|---|
| 元データ | 国土数値情報 A31a 2025年度 | 同左（**同じZIP**） | 石川県 洪水浸水想定区域図オープンデータ | 同左（**同じ入力ファイル**） |
| 対象 | 高知県 宇治川 浸水深（想定最大規模） | 高知県 宇治川 浸水継続時間 | 石川県 犀川（想定最大規模） | 同左 |
| 値属性 | `A31a_205`（Integer） | `A31a_305`（Integer） | `浸水深`（Real） | `浸水深`（Real） |
| 値の種別 | rank（1〜4 の4種類） | rank（1〜3 の3種類） | depth（0.01〜6.41 m） | depth |
| タイル種別 | palette（**強制**） | palette（**強制**） | numeric | palette（明示指定） |
| ランク定義 | `water-depth-6rank` | `flood-duration-7rank` | —（凡例を持たない） | `water-depth-8rank` |
| CRS | EPSG:6668（地理座標系） | 同左 | EPSG:4612（JGD2000） | 同左 |
| メッシュ | 5m（経度0.225″×緯度0.15″） | 10m（経度0.45″×緯度0.3″） | 5m（経度0.2232″×緯度0.1512″） | 同左 |
| 最大ZL | 18（ネイティブ15＋3） | 17（ネイティブ14＋3） | 18（ネイティブ15＋3） | 18 |
| フィーチャ数 | 1,547 | 1,125 | 1,397,147 | 1,397,147 |
| 元データ容量 | 1.5 MB | 同左 | 238 MB（ZIP 37 MB） | 同左 |
| 生成タイル（GDAL 3.13.4） | 329 枚 | 112 枚 | 4,018 枚 | 4,018 枚 |
| 検証 | PASS（凡例の6色中4色が出現） | PASS（7色中3色が出現） | PASS（復号値域 0.01〜6.41） | PASS（8色中6色が出現） |

### `ishikawa-saigawa-*` — 同じ入力から別形式を出す

[数値PNGの設定](config/ishikawa-saigawa-numeric.conf.example)では浸水深を 0.01 m 刻みで保持する。
[パレットPNGの設定](config/ishikawa-saigawa-palette.conf.example)では `TILE_TYPE=palette` とし、`RANK_DEF` に浸水深の8区分を指定する。
数値PNGの色は数値を符号化したもので、地図上の色分けにはパレットPNGを使う。

### `ksj-*` — 同じZIPの別属性は別データセットにする

宇治川の `A31a_205` は浸水深の区分コード、`A31a_305` は浸水継続時間の区分コード。
例えば後者の `1` は「12時間未満」を表す。元の時間を示す数値としては使えない。
同じ河川でもメッシュはそれぞれ 5 m と 10 m なので、最大ズームも 18 と 17 に分かれる。

## 自動判定する項目

案件ごとに違う値は、設定に `auto` と書けば実データから判定する。
判定根拠は必ず `output/<id>/inspect/report.md` に残るので、鵜呑みにせず確認してから流すこと。

| 設定 | `auto` の判定内容 |
|------|-----------------|
| `SRC_SRS="auto"` | 入力に埋め込まれた CRS を使う。無ければエラーで止める（推測しない） |
| `RASTER_GRID="auto"` | メートル単位の投影格子はその座標系で保持し、地理座標系は経緯度格子を使う |
| `VALUE_FIELD="auto"` | 既知の属性名（`A31a_205` 等、`tools/inspect_inputs.py` の `FIELD_HINTS`）に一致するものを優先。無ければ値が変化する数値型属性を推定 |
| `VALUE_KIND="auto"` | 整数値で 32 種類以下・値域 0〜32 ならランク、それ以外は実数値 |
| `TILE_TYPE="auto"` | rank → palette、depth → numeric |
| `MESH_SIZE="auto"` | 頂点の間隔を調べる。投影格子では全頂点とファイル間の格子の整合も検査する |
| `MAX_ZOOM="auto"` | ネイティブZL ＋ `MAX_ZOOM_MARGIN`（既定3）、`MAX_ZOOM_CAP`（既定18）でクリップ |

ファイル間で CRS・値属性・値の種別が食い違う場合はエラーで止める。国土数値情報の
都道府県 ZIP には想定最大規模（`A31a_205`）・浸水継続時間（`A31a_305`）・
家屋倒壊等氾濫想定区域（`A31a_405`）が同居しており、
これらは意味も凡例も別物なので 1 データセットにまとめてはいけない。

## 設計上の判断

### 縮小方法は `near` から変えない

これは「好みの問題」ではなく、**どちらの仕様も画素値に意味を持たせている**ことの帰結。

- パレットPNG: ピクセル値（RGB）から凡例項目を引く。凡例に無い色が出たら値を引けない。
- 数値PNG: RGB を 24 ビット整数として解釈する。バイト境界をまたぐ非線形な符号化なので、
  チャンネルごとの平均には意味がない。

`near` はどのバンドも同じ元ピクセルを採るため、色の組み合わせが崩れない。
`average` / `bilinear` はチャンネルを独立に混ぜるので中間色が生まれる。

旧版で `TILE_RESAMPLING="average"` を試した結果を示す。現行版は `near` または `nearest` のみ受け付ける。

| | 出現した色 | 凡例外の画素 |
|---|---|---|
| `near`（既定） | 4 色（すべて凡例内） | 0 px |
| `average` | 351 色 | **163,963 px / 347 色** |

凡例外の画素は ZL9 から ZL18 まで全レベルに現れた（ZL18 で 81,781 px）。
`gdal raster tile` には `--resampling nearest` と `--overview-resampling nearest` の両方を指定する。

`mode` は「最頻値」なので一見よさそうだが、GDAL はバンドごとに独立して計算するため、
R は色Aから・G は色Bから、という組み合わせが生まれうる。使わない。

### 元データの1マスをラスタライズ後の1画素に合わせる

`RASTER_GRID=auto` では次のように格子を決める。

- **地理座標系**では従来どおり EPSG:4326 の経緯度格子を使い、`-tap` で原点を合わせる。
- **メートル単位の投影座標系**では元の座標系のまま、全入力の左下を基準に
  `-te` で範囲を指定する。たとえば5 m四方の区画を5 m四方の1画素にする。
  原点が0から5 mの整数倍だけ離れていない場合も元の境界を保てる。
  `MESH_SIZE=auto` では軸に平行な正方格子を対象とし、全頂点とファイル間の原点・間隔を検査する。
  重なりのない入力を用意する。重複区画の優先順位は決めない。

規定外の間隔や格子状でない入力は `MESH_SIZE` を明示する。この場合は指定した
解像度でラスタライズするので、元の1マスと1画素の対応は保証されない。
旧版の経緯度格子を指定して比較する場合は `RASTER_GRID=geographic` とする。
格子の決定は `inspect/inputs.json` の `grid_srs` と `grid_bounds` で確認できる。
TileJSON の `bounds` はいずれも経緯度。

### 拡大倍率とタイルの画素位置

`UPSCALE=2` は1画素を縦横2倍に複製する。最初に別の区画を取り込むと、
後から倍率を上げても正しい値には戻らない。[名古屋市での倍率比較](https://github.com/shiwaku/hazard-map-tile-pipeline/issues/9)
では同じ中間格子からの2倍と20倍でPNGが一致したため、既定の2倍を維持した。

投影格子は RGBA 化の後に `tools/align_xyz.py` が最大ズームのタイル外縁に合わせて
EPSG:3857 の VRT を作る。最近傍法と `errorThreshold=0`（[gdalwarp の -et 0](https://gdal.org/en/stable/programs/gdalwarp.html#approximate-transformation)）
で、画素の中心が属する区画を参照する。元の区画の境界上やその直近では、
クリックした位置と画素中心が別の区画に入ることがある。

実数値は単位に合わせて `NUM_UNIT`、`NUM_FACTOR`、`NUM_OFFSET` を指定する。
たとえば0.0001 m刻みを保つには係数0.0001を使う。属性名から単位は判定しない。

### 最大ズームレベルの決め方

タイル解像度がメッシュ 1 辺に最も近い ZL を**ネイティブZL**とする。
ZL *z* のタイル解像度（256px タイル）は緯度 φ において

```
res(z) = 156543.033928 × cos(φ) / 2^z   [m/px]
```

なので `round(log2(res(0) / mesh))` で求まる。既定はこれに 3 段足して
（＝メッシュ 1 辺が約 8px になる）、18 でクリップする。

北緯35°では 5 m メッシュが最大 ZL18、10 m が ZL17、25 m が ZL15 になる。
手動で指定する場合は `MAX_ZOOM` を設定する。

### メッシュサイズの測り方

メッシュ境界に沿ったポリゴンの頂点から、隣り合う異なる座標値の差を集計する。
経緯度格子では角度、メートル単位の投影格子では距離を使う。

| 入力の例 | 頂点間隔 | ラスタライズ時の格子 |
|---|---|---|
| 宇治川・浸水深 | 経度 0.225″ × 緯度 0.150″ | EPSG:4326、約 5 m 相当 |
| 名古屋市・浸水深 | 東西 5 m × 南北 5 m | EPSG:2449、5 m 四方 |
| 名古屋市・浸水継続時間 | 東西 25 m × 南北 25 m | EPSG:2449、25 m 四方 |

投影格子を保持する場合、角度への換算は行わない。
XYZタイル用の座標変換は、ラスタライズと拡大、RGBAへの変換を終えた後に行う。

### 凡例の色は一意でなければならない

産総研の JSON凡例フォーマットは「r, g, b の組み合わせがファイル内で一意」を要求する。
色が重複するとピクセル値から凡例項目を一意に引けない。
`tools/rankdef.py` は定義ファイルの読み込み時にこれを検証する。

### `gdaldem` のカラーマップに `nv` 行を書かない

`nv` 行はバンドの NoData 値に展開されるため、ランク値より後ろに置くと
「LUT が単調非減少でない」というエラーになる。このパイプラインでは
パレット経路のラスターの NoData を常に `nodata_rank`（既定 0）にしているので、
`nv` を使わず `0 0 0 0 0` という数値行で表す。

### ランク定義は 1 か所にまとめる

`colors/*.json` にランク値・しきい値・配色・出典をまとめ、そこから

- `gdaldem color-relief` 用カラーマップ
- 産総研 JSON凡例フォーマットの `legend.json`
- 実数値 → ランクの分類 SQL（`CASE WHEN`）

を生成する。しきい値と配色が別ファイルに散ると、片方だけ直して不整合を起こす。

同梱の定義:

| ファイル | 内容 | 出典 |
|---|---|---|
| `colors/water-depth-6rank.json` | 浸水深 6 ランク | 国土数値情報 浸水ランクコード ＋ 洪水浸水想定区域図作成マニュアル（第4版）図-7.2-1 |
| `colors/water-depth-8rank.json` | 浸水深 8 ランク（詳細版） | 同マニュアル 図-7.2-2 / 表-7.2 |
| `colors/flood-duration-7rank.json` | 浸水継続時間 7 ランク | 国土数値情報 浸水継続時間ランクコード ＋ 同マニュアル 表-7.4 |

## ビューワ

`viewer/` は MapLibre GL JS と Vite で構築した、タイルの表示と地点照会のためのビューワ。

- `output/` 以下の全タイルセットを 1 レイヤーずつ並べる（`datasets.json` から自動列挙）
- **地点の照会は表示中の縮尺にかかわらず最大ズームの画素を使う**。縮小表示の色と異なる場合がある。
  パレットPNGは色から
  `legend.json` の凡例項目を引き、数値PNGは RGB から実数を復号し、係数・オフセットに合わせて小数桁を表示する
- レイヤーごとの ON/OFF・不透明度・凡例・「この範囲へ」
- 背景は 国土地理院 最適化ベクトルタイル（淡色）／全国最新写真 を切替
- ライト／ダークテーマ（淡色スタイルは明度を反転してダーク化）
- PWA（オフラインキャッシュはしない。常に最新を取る Service Worker）
- `?debug` で診断 HUD

ラスタータイルには属性を持つ地物が無いので、ベクトル版の
`queryRenderedFeatures` によるハイライトは使えない。代わりに読み取った画素の位置に
点を打ち、値はタイル画像から直接取り出す。この「画素から値を引く」処理が
グリッドPNGタイル仕様の使い方そのものなので、ビューワが仕様の動作確認も兼ねる。

### 実装で踏んだ落とし穴

- **`new URL('./{z}/{x}/{y}.png', base)` は使えない。** 中括弧が `%7Bz%7D` に
  パーセントエンコードされ、以降の `{z}` 置換が一致せず全タイルが 404 になる。
  `resolveTemplate()` で文字列連結して解決している。
- **Service Worker の `controllerchange` で無条件に reload してはいけない。**
  初回訪問では「未制御 → activate」で必ず一度発火するため、初回に必ずページが
  読み直される。そのとき URL には `hash: true` が書いたハッシュが付いているので、
  「URL で位置指定が無い初回だけデータ範囲に合わせる」判定が壊れる。
  `navigator.serviceWorker.controller` の有無を先に見て、本当の更新時だけ reload する。
- **`fitBounds` は `duration: 0` で呼ぶ。** アニメーション中に `hash: true` の
  hashchange が割り込むと元の位置へ戻されることがある。
- **タイルの 404 は「取得失敗」ではなく「値が無い」。** このパイプラインは
  `gdal raster tile --skip-blank` で完全透明タイルを出力しないため、404 は無効値として扱う。

## 仕様への適合

産総研「グリッドPNGタイル 仕様」(0.1, 2020-12-15) に沿う。

**パレットPNGタイル**

- ピクセル値 `pv = 2^16 r + 2^8 g + b`。凡例情報は `tiles/legend.json`（JSON凡例フォーマット）
- 無効値は不透明度 0。ランク 0（浸水なし）を透明にするので、背景地図に重ねられる
- 同仕様の解説ページは、国土交通省「重ねるハザードマップ」のデータ配信を
  パレットPNGタイルの適合例として挙げている

**数値PNGタイル**

- `r' = r`（`r < 2^7`）または `r - 2^8`（`r ≧ 2^7`）、`v = f (2^16 r' + 2^8 g + b) + o`
- 係数 `f` とオフセット `o` は `tiles/tiles.json` の `datapng.numeric` に書く。
  これが無いと受け取り側は画素値から値を復元できない
- 既定の `f = 0.01`、`o = 0` では、表現範囲は −83,886.08 〜 83,886.07。単位が m なら 1 cm 刻みになる

[符号化処理](tools/encode_numeric.py)では、`(v - o) / f` を最も近い整数に丸めて符号付き24ビットで格納する。
数値の 0 は有効値として扱える。無効な画素は透明になる。

## ディレクトリ構成

```
.
├── .github/workflows/
│   └── pages.yml             … 同梱サンプルを通して GitHub Pages に公開する CI
├── colors/                   … ランク定義（値・しきい値・配色・出典）
├── config/
│   ├── sample.conf.example                 … 設定テンプレート
│   ├── ksj-flood-ujigawa.conf.example      … ランク → パレットPNG
│   ├── ksj-duration-ujigawa.conf.example   … 同じ河川の浸水継続時間
│   ├── ishikawa-saigawa-numeric.conf.example… 実数値 → 数値PNG
│   └── ishikawa-saigawa-palette.conf.example… 同じ入力を → パレットPNG
├── data/                     … 入力データ（gitignore／公開データのみ）
├── output/                   … 中間・出力（gitignore）
├── scripts/
│   ├── 00_fetch_data.sh … Step 0: サンプルデータ取得（任意）
│   ├── 01_inspect.sh … 05_make_metadata.sh
│   ├── run_pipeline.sh  … Step 1〜5 の一括実行（--from / --to）
│   ├── serve.sh         … ローカルプレビュー
│   ├── build_site.sh    … 公開用サイトの組み立て（_site/）
│   └── lib/common.sh    … 設定ロード・既定値・ログ
├── tests/                    … 投影格子・タイルの画素位置・ビューワの回帰テスト
├── tools/
│   ├── inspect_inputs.py  … 入力検査・auto 値の解決
│   ├── align_xyz.py       … 投影格子を最大ズームのXYZ画素に合わせる
│   ├── rankdef.py         … ランク定義 → カラーマップ / 凡例 / 分類SQL
│   ├── encode_numeric.py  … 実数値ラスター → 数値PNG の RGBA
│   ├── make_metadata.py   … tiles.json / legend.json
│   ├── validate_tiles.py  … 生成タイルの仕様適合検証
│   ├── make_dataset_index.py … output/ を走査して datasets.json を作る
│   └── fetch_data.py      … ZIP の取得と CP932 ファイル名の展開
└── viewer/                … MapLibre ビューワ（Vite + TypeScript）
    ├── src/
    │   ├── main.ts        … 地図・UI・クリックでの画素読み取り
    │   ├── layers.ts      … タイルセットの読込・凡例・画素→値の復号
    │   ├── basemap.ts     … 背景地図（淡色／写真、ダーク化）
    │   ├── theme.ts       … ライト／ダークの保存と適用
    │   ├── pale-style.json… 地理院 最適化ベクトルタイルのスタイル
    │   └── style.css
    ├── public/            … PWA マニフェスト・Service Worker・アイコン
    └── vite.config.ts     … dev で output/ を /data として配信する
```

## サンプルデータの出典

| データ | 提供元 | ライセンス |
|---|---|---|
| 洪水浸水想定区域データ（河川単位）2025年度 A31a | 国土交通省 国土数値情報 | CC BY 4.0 |
| [洪水浸水想定区域図オープンデータ](https://www.pref.ishikawa.lg.jp/kasen/sinsui-m/opendata.html)（犀川・想定最大規模） | 石川県 | 「オープンデータ」として公開。CC 等の明示は無い（下記） |

石川県のデータは、県が「オープンデータ」として公開しているもので、県のオープンデータの
定義も「営利目的、非営利目的を問わず二次利用可能なルールが適用されたもの」としているが、
配布ページにも県のサイトポリシーにも CC ライセンスの明示が無い。出典を明記して利用している。
明示ライセンスが要る用途では、[東京都の浸水予想区域図（浸水深・地盤高データ、CC BY）](https://catalog.data.metro.tokyo.lg.jp/dataset/t000014d0000000029)
や福島県の津波浸水想定（CC BY 2.1 JP）が同じ MAXALL 系のデータとして使える。

`data/` の中身はリポジトリに含めない。`00_fetch_data.sh` で各自取得する。

## ライセンス

このリポジトリのコードは [Apache License 2.0](LICENSE)。

`data/` に取得するデータはそれぞれの提供元のライセンスに従う（上表参照）。
生成したタイルを配信する場合は、元データの出典表記を必ず添えること。

## 関連

- [aerial-photo-tile-pipeline](https://github.com/shiwaku/aerial-photo-tile-pipeline)
  … 航空写真（正射画像）から XYZ ラスタータイルを生成するパイプライン。
  スクリプト構成・設定ファイル方式・`auto` 解決の考え方を揃えている。
- [mlit-urban-planning-converter](https://github.com/shiwaku/mlit-urban-planning-converter)
  … 都市計画決定GISデータのビューワ。`viewer/` はこちらを土台にしている。

## 参考

- [産総研 データPNG](https://gsj-seamless.jp/labs/datapng/) / [グリッドPNGタイル](https://gsj-seamless.jp/labs/datapng/gridpngtile.html) / [仕様](https://gsj-seamless.jp/labs/datapng/gridpngtileSpec.html)
- [浸水想定区域図データ電子化ガイドライン（第5.1版）](https://www.mlit.go.jp/river/shishin_guideline/bousai/saigai/tisiki/syozaiti/pdf/e-guideline.pdf)
- [洪水浸水想定区域図作成マニュアル（第4版）](https://www.mlit.go.jp/river/shishin_guideline/pdf/manual_kouzuishinsui_1710.pdf)
- [国土数値情報 洪水浸水想定区域データ（河川単位）](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-A31a-2025.html)
- [ハザードマップポータルサイト オープンデータ配信](https://disaportal.gsi.go.jp/hazardmapportal/hazardmap/copyright/opendata.html)
- [GDAL: gdal_rasterize](https://gdal.org/en/stable/programs/gdal_rasterize.html) / [gdaldem](https://gdal.org/en/stable/programs/gdaldem.html) / [gdal raster tile](https://gdal.org/en/stable/programs/gdal_raster_tile.html)
- [TileJSON 2.2.0 仕様](https://github.com/mapbox/tilejson-spec/tree/master/2.2.0)
