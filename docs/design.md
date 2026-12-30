# 設計と実装

[実行手順](../README.md)　[設定例](usage.md)　[検証結果とテスト手順](validation.md)

## 処理の流れ

[run_pipeline.sh](../scripts/run_pipeline.sh) が Step 1〜5 を実行する。各スクリプトの第1引数は設定ファイル。
以下のパスは `output/<DATASET_ID>/` を基準とする。取得した原本は `SRC_DIR` に置く。

| 工程 | 処理 | 主な生成物 |
|---|---|---|
| [0 取得](../scripts/00_fetch_data.sh)（任意） | サンプルのZIPを取得して展開 | 入力ポリゴン |
| [1 検査](../scripts/01_inspect.sh) | 属性・値の分布・座標系・格子・ズーム範囲を決める | `inspect/inputs.json`、`inspect/report.md` |
| [2 前処理](../scripts/02_prepare.sh) | 座標系と属性を統一し、必要に応じて実数値を区分に変換 | `work/prepared.gpkg` の `_value` 列 |
| [3 ラスタライズ](../scripts/03_rasterize.sh) | `gdal_rasterize` で画素に変換し、最近傍法で拡大 | `work/value.tif`、`work/value_hires.tif` |
| [4 タイル生成](../scripts/04_make_tiles.sh) | 色付けまたは数値の符号化、投影格子の位置合わせ、`gdal raster tile` | `tiles/{z}/{x}/{y}.png` |
| [5 メタデータ](../scripts/05_make_metadata.sh) | TileJSONとパレットPNG用の凡例を作成 | `tiles/tiles.json`、`tiles/legend.json` |

[入力検査](../tools/inspect_inputs.py)の判定は `inputs.json` の `decisions` に保存し、後続のステップで再利用する。
複数ファイルの座標系、値属性、値の種別が一致しない場合は処理を停止する。
量や階級の入力に重複区画がある場合は、あらかじめ採用する値を決めておく。順序を持たない `category` では有効な区域同士の内部の重複を検出し、処理を止める。

## 格子とズーム

### 元データの1マスをラスタライズ後の1画素に合わせる

`RASTER_GRID=auto` では次のように格子を決める。

- **地理座標系**では EPSG:4326 の経緯度格子を使い、`-tap` で原点を合わせる。
- **メートル単位の投影座標系**では元の座標系のまま、全入力の左下を基準に
  `-te` で範囲を指定する。たとえば5 m四方の区画を5 m四方の1画素にする。
  元の原点が 5 m の整数倍にない場合も境界を保てる。
  `MESH_SIZE=auto` では軸に平行な正方格子を対象とし、全頂点とファイル間の原点・間隔を検査する。

規定外の間隔や格子状でない入力は `MESH_SIZE` を明示する。この場合は指定した
解像度でラスタライズするので、元の1マスと1画素の対応は保証されない。
旧版の経緯度格子を指定して比較する場合は `RASTER_GRID=geographic` とする。
格子の決定は `inspect/inputs.json` の `grid_srs` と `grid_bounds` で確認できる。
TileJSON の `bounds` はいずれも経緯度。

### メッシュサイズの測り方

メッシュ境界に沿ったポリゴンの頂点から、隣り合う異なる座標値の差を集計する。
経緯度格子では角度、メートル単位の投影格子では距離を使う。

| 入力の例 | 頂点間隔 | ラスタライズ時の格子 |
|---|---|---|
| 宇治川・浸水深 | 経度 0.225″ × 緯度 0.150″ | EPSG:4326、5 m 相当 |
| 名古屋市・浸水深 | 東西 5 m × 南北 5 m | EPSG:2449、5 m 四方 |
| 名古屋市・浸水継続時間 | 東西 25 m × 南北 25 m | EPSG:2449、25 m 四方 |

投影格子を保持する場合、角度への換算は行わない。
XYZタイル用の座標変換は、ラスタライズと拡大、RGBAへの変換を終えた後に行う。

### 拡大とXYZタイルの位置合わせ

`UPSCALE=2` は縦横に同じ値を複製する。拡大前に別のメッシュを取り込むと、後から倍率を上げても位置は直らない。
[名古屋市での倍率比較](validation.md#名古屋市での検証)では2倍と20倍の出力が一致した。

投影格子は RGBA 化の後に [align_xyz.py](../tools/align_xyz.py) が最大ズームのタイル外縁に合わせて
EPSG:3857 の VRT を作る。最近傍法と `errorThreshold=0`（[gdalwarp の -et 0](https://gdal.org/en/stable/programs/gdalwarp.html#approximate-transformation)）
で、画素の中心が属する区画を参照する。元の区画の境界上やその直近では、
クリックした位置と画素中心が別の区画に入ることがある。

`gdal raster tile` の出力は WebMercatorQuad、XYZ、256 × 256 画素。
最大ズームに `--resampling nearest`、下位ズームに `--overview-resampling nearest` を指定する。
最近傍法なら全バンドが同じ元画素を参照する。平均や線形補間では凡例外の色や異なる数値が生じる。
バンドごとに最頻値を取る方式でも、元にないRGBの組み合わせを作る可能性がある。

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

## 画素値とメタデータ

産総研「グリッドPNGタイル 仕様」(0.1, 2020-12-15) に沿う。

**パレットPNGタイル**

- ピクセル値 `pv = 2^16 r + 2^8 g + b`。凡例情報は `tiles/legend.json`（JSON凡例フォーマット）
- 無効値は不透明度 0。透明用の `nodata_rank` は既定で 0。有効な区分が 0 の場合は別の未使用コードを指定する
- 同仕様の解説ページは、国土交通省「重ねるハザードマップ」のデータ配信を
  パレットPNGタイルの適合例として挙げている

**数値PNGタイル**

- `r' = r`（`r < 2^7`）または `r - 2^8`（`r ≧ 2^7`）、`v = f (2^16 r' + 2^8 g + b) + o`
- 係数 `f` とオフセット `o` は `tiles/tiles.json` の `datapng.numeric` に書く。
  これが無いと受け取り側は画素値から値を復元できない
- 既定の `f = 0.01`、`o = 0` では、表現範囲は −83,886.08 〜 83,886.07。単位が m なら 1 cm 刻みになる

[符号化処理](../tools/encode_numeric.py)では、`(v - o) / f` を最も近い整数に丸めて符号付き24ビットで格納する。
数値の 0 は有効値として扱える。無効な画素は透明になる。

### 凡例の色は一意でなければならない

産総研の JSON凡例フォーマットは「r, g, b の組み合わせがファイル内で一意」を要求する。
色が重複するとピクセル値から凡例項目を一意に引けない。
[rankdef.py](../tools/rankdef.py) は定義ファイルの読み込み時にこれを検証する。

### `gdaldem` のカラーマップに `nv` 行を書かない

`nv` 行はバンドの NoData 値に展開されるため、ランク値より後ろに置くと
「LUT が単調非減少でない」というエラーになる。このパイプラインでは
`nodata_rank` に透明な色を割り当て、有効な区分と合わせて数値順に並べる。例えば既定の 0 は `0 0 0 0 0` と表す。

### ランク定義は 1 か所にまとめる

`colors/*.json` にランク値・しきい値・配色・出典をまとめ、そこから

- `gdaldem color-relief` 用カラーマップ
- 産総研 JSON凡例フォーマットの `legend.json`
- 実数値 → ランクの分類 SQL（`CASE WHEN`）

を生成する。量から区分を求める場合、下限 `min` を含み上限 `max` を含まない。区分コードとラベルだけの凡例からは実数値のしきい値を生成しない。

#### 同梱のランク定義

| ファイル | 内容 | 出典 |
|---|---|---|
| `colors/water-depth-6rank.json` | 浸水深 6 ランク | 国土数値情報 浸水ランクコード ＋ 洪水浸水想定区域図作成マニュアル（第4版）図-7.2-1 |
| `colors/water-depth-8rank.json` | 浸水深 8 ランク（詳細版） | 同マニュアル 図-7.2-2 / 表-7.2 |
| `colors/flood-duration-7rank.json` | 浸水継続時間 7 ランク | 国土数値情報 浸水継続時間ランクコード ＋ 同マニュアル 表-7.4 |
| `colors/nagoya-depth.json` | 名古屋市の浸水深 7 区分（m） | 市の洪水ハザードマップの区分、独自配色 |
| `colors/nagoya-duration.json` | 名古屋市の浸水継続時間 6 区分（分と推定） | 同上 |
| `colors/nagoya-tsunami-start.json` | 津波の浸水開始時間 9 区分 | 名古屋市の津波ハザードマップ、独自配色 |
| `colors/ksj-hazard-area.json` | 家屋倒壊等氾濫想定区域の区分 | 国土数値情報の危険区域区分コード、独自配色 |

[検証用の指標と受入条件](hazard-indicators.md)に、元の区分、欠損、位置の扱いをまとめた。

## ビューワの実装

[地図の操作と地点照会](../viewer/src/main.ts)と[タイルの取得・復号](../viewer/src/layers.ts)を分けている。
MapLibre GL JS でレイヤーを表示し、クリック時には該当する最大ズームのタイルから画素を直接取得する。
レイヤーを切り替えた場合や再クリックした場合は、古い照会の結果を表示しない。

- `datasets.json` からタイルセットを列挙し、レイヤーごとに表示状態、不透明度、凡例、表示範囲を管理する。
- パレットPNGはRGBから凡例を参照する。数値PNGは係数・オフセットに合わせて小数桁を表示する。
- 背景は国土地理院の最適化ベクトルタイル（PMTiles）と全国最新写真を切り替えられる。ハザードレイヤーは配信用にPMTiles（可逆WebP）、開発用にXYZ（PNG）を使う。
- ライト・ダークテーマと診断表示（`?debug`）を備える。

### 実装上の注意

- タイルのURLは `resolveTemplate()` で組み立てる。`new URL()` で中括弧をエンコードすると `{z}` などの置換が失敗する。
- Service Worker はオフラインキャッシュを持たない。初回の `controllerchange` での再読込を避けるため、登録前の `navigator.serviceWorker.controller` を確認する。
- `fitBounds` は `duration: 0` で実行し、アニメーション中にURLのハッシュ変更で表示位置が戻るのを防ぐ。
- 完全に透明なタイルは `--skip-blank` で省略する。PMTiles内に該当座標がない場合や、XYZで404が返る場合は値なしとして扱う。PMTilesの通信・復号エラーは取得失敗と表示する。

## 開発と公開

開発時は `viewer/` で `npm ci` の後に `npm run dev` を実行する。[開発サーバー](http://localhost:8000/)は `output/` を `/data` に割り当てる。
公開用のファイルだけを用意する場合はリポジトリのルートで次を実行する。

```bash
(cd viewer && npm ci && npm run build)
./scripts/build_site.sh
```

[build_site.sh](../scripts/build_site.sh) は `_site/` を作り直し、ビューワと `tiles.json` のある全タイルセットを収録する。
[pack_pmtiles.py](../tools/pack_pmtiles.py) が `output/<DATASET_ID>/tiles/{z}/{x}/{y}.png` を可逆WebPに変換し、レイヤー別に `_site/<DATASET_ID>.pmtiles` へ格納する。PNGとPMTilesはどちらもGitの管理対象外。

- 数値はRGBの各バイト、区分は凡例の色に意味がある。[PillowのWebP保存設定](https://pillow.readthedocs.io/en/stable/handbook/image-file-formats.html#webp)で `lossless=True` と `exact=True` を指定し、透明画素のRGBも保持する。全件を読み戻し、元のXYZ座標とRGBAに差があればビルドを停止する。
- [PMTiles](https://docs.protomaps.com/pmtiles/)のメタデータには、数値の係数・オフセット・単位または区分の凡例と出典を含める。`datasets.json` にも同じ情報を持たせ、レイヤー一覧の表示時に全ファイルの読み込みが発生しないようにする。
- 配信にはHTTP Rangeが必要。MapLibreの描画と地点照会で同じPMTilesインスタンスを使い、照会時は `getZxy` で最大ズームの画像を取得する。色空間変換を無効にして画素を読み、XYZと共通の式で復号する。

`inspect/` と `work/` は含まない。公開前に収録するデータセットと出典を確認する。
Vite の `base: './'` とタイルの相対URLによりサブパスでも表示できる。

[公開デモの更新](deployment.md)では、実データの変換と全画素照合をデータ更新時に手元で行う。
PRでは変更箇所に応じてビューワのビルドや回帰テストを行う。公開に関係する変更が `main` に入ると、
[GitHub Actions](../.github/workflows/pages.yml) が指定した版のPMTilesと一覧をGitHub Releasesから取得し、SHA-256を照合してビューワと一緒に [GitHub Pages](https://shiwaku.github.io/hazard-map-tile-pipeline/) に公開する。

## ディレクトリ構成

```
.
├── .github/workflows/
│   ├── pages.yml             … ビューワのテストと固定版のタイルを使った公開
│   └── pipeline.yml          … 変換処理の回帰テスト
├── docs/                     … 設定例・設計・検証記録・テスト手順
├── colors/                   … ランク定義（値・しきい値・配色・出典）
├── config/
│   ├── sample.conf.example                 … 設定テンプレート
│   ├── pages-tiles.json                    … 公開データのタグ、対象とSHA-256
│   ├── ksj-flood-ujigawa.conf.example      … ランク → パレットPNG
│   ├── ksj-duration-ujigawa.conf.example   … 同じ河川の浸水継続時間
│   ├── ishikawa-saigawa-numeric.conf.example… 実数値 → 数値PNG
│   ├── ishikawa-saigawa-palette.conf.example… 同じ入力を → パレットPNG
│   └── nagoya-*.conf.example             … 浸水深・浸水継続時間を各2形式で出力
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
│   ├── pack_pmtiles.py    … 可逆WebPのPMTiles作成と全画素照合
│   ├── pages_tiles.py     … 公開するPMTilesの選択、取得と照合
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
