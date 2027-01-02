# 設計と実装

このパイプラインでは、**原典の値をどの位置に置くか**と、**各画素からどの値を読み戻せるか**を別々に検査します。前者は入力の仕様・格子・座標変換で、後者は区分の定義・数値の丸め・画像の保存方法で決まります。

[対応する標準メッシュ](mlit.md)　[設定方法](usage.md)　[指標の受入条件](hazard-indicators.md)　[検証結果](validation.md)

## 処理の流れ

[run_pipeline.sh](../scripts/run_pipeline.sh) はStep 1〜5を実行します。取得とPMTilesへの変換は別コマンドです。表の相対パスはStep 1〜5では `output/<DATASET_ID>/` が基準です。

| 工程 | 処理 | 主な生成物 |
|---|---|---|
| [0 取得](../scripts/00_fetch_data.sh)（任意） | サンプルのZIPを取得して展開 | `SRC_DIR` 内の原典 |
| [1 検査](../scripts/01_inspect.sh) | 属性・値の分布・座標系・格子・ズーム範囲を決める | `inspect/inputs.json`、`inspect/report.md`、`inspect/pipeline.json`、標準入力では `inspect/mlit.gpkg` |
| [2 前処理](../scripts/02_prepare.sh) | 座標系と属性を統一し、必要に応じて実数値を区分に変換 | `work/prepared.gpkg` の `_value` 列 |
| [3 ラスタライズ](../scripts/03_rasterize.sh) | `gdal_rasterize` で画素に変換し、最近傍法で拡大 | `work/value.tif`、`work/value_hires.tif` |
| [4 タイル生成](../scripts/04_make_tiles.sh) | 色付けまたは数値の符号化、投影格子の位置合わせ、`gdal raster tile` | `tiles/{z}/{x}/{y}.png` |
| [5 メタデータ](../scripts/05_make_metadata.sh) | TileJSONとパレットPNG用の凡例を作成 | `tiles/tiles.json`、`tiles/legend.json` |
| [配信用に変換](../tools/pack_pmtiles.py) | レイヤー単位で可逆WebPを収録し、元PNGと照合 | `_site/<ID>.pmtiles`、`_site/datasets.json` |

### 標準メッシュを読む場合

`MLIT_FILE` を指定した場合、Step 1で次の順に処理します。

1. [mlit_input.py](../tools/mlit_input.py) が原典と最も近い `METADATA.CSV` を選びます。`MAXALL_*.SHP` は6桁または8桁の分割番号に限定し、全域版、時間表、他のケースの混入を防ぎます。
2. [mlit_tables.py](../tools/mlit_tables.py) がファイル名と水害から列、指標、単位、時間の起点を決定します。指標を変更するには `VALUE_FIELD` を指定します。選択列と異なる指標名や時間の起点を設定すると停止します。浸水頻度はコード、それ以外の対象値は量です。
3. [mlit_mesh.py](../tools/mlit_mesh.py) がコードから格子を復元し、全メッシュの四隅を照合します。SHPの座標が許容範囲内で丸められている場合も、変換にはコードから求めた位置を使います。
4. 選択した値と形状をGeoPackageに書き、メッシュコードを主キーにします。分割ファイルをまたぐ重複もエラーになります。共通の値検査を通った結果を `inspect/mlit.gpkg` として保存し、Step 2の入力をこの1ファイルに限定します。

### 従来のポリゴンを読む場合

`MLIT_FILE` が空なら、[入力検査](../tools/inspect_inputs.py)で対象レイヤーの属性・座標系・格子を調べます。属性の候補や種別の推定には標本を使い、出力する値の範囲や凡例との対応は全件で調べます。複数ファイルの座標系、値属性、値の種別が食い違う場合は停止します。

有効値に図形がない場合はファイル名、件数、地物ID（FID）の例を示して停止します。NULLと区分の透明コードは除きます。原値が0の量は有効です。

全ファイルの座標系と値の種別が確定したら、SQLiteの一時ファイルに図形を格納して重なりを調べます。RTreeで候補を絞り、倍精度の外接矩形と図形の内部を順に比較します。境界を共有するだけなら通します。量・階級は原値が異なる重なり、`category` は同じコードでも内部の重なりがあれば停止します。

Step 2は `inspect/inputs.json` に記録したファイルとレイヤーを検査順に読みます。SHPの文字コードはファイルごとにStep 1で決め、重なりの検査と `ogr2ogr` の変換で同じ指定を使います。数値出力はすべての入力で `_value` を実数型にそろえ、先頭の列が整数型でも後続の小数を保ちます。階級と区域のコードは整数のまま扱い、量から区分を作るときは丸める前の値で分類します。

[変換結果の検査](../tools/check_prepared.py)では追加件数をファイルごとにStep 1の有効件数と照合します。行数が一致しても、修復でポリゴンが線に変わると値が消えます。そこで、追加した全件に面積のあるポリゴンが残っていることも確認します。`-makevalid` で変換や検査に失敗した場合は、GeoPackageを作り直し、修復を外して全体を再試行します。再試行にも失敗すると停止します。`category` では[ラスタライズ後の消失](hazard-indicators.md#変換から照会までの受入条件)も検査します。

### 検査から再開するときの情報

| `inspect/inputs.json` のキー | 用途 |
|---|---|
| `files` | 座標系、属性、標本での統計、全件検査の結果。標準入力では正規化したメッシュの情報 |
| `equal_overlap_pairs` | 従来のポリゴン入力で同じ原値を持ち、内部が重なる地物の組数 |
| `decisions` | 値属性と種別、格子の座標系・範囲・間隔・画素数、出力形式、ズーム、数値の係数・オフセット・単位。Step 2以降はここから判定結果を読む |
| `mlit` | 標準入力だけに記録。指定した原典と列、水害、読んだファイルごとの件数、測地系、分割数、配布情報、注意事項 |
| `indicator`、`forcing` | 指標と[前提降雨](usage.md#前提降雨を記録する)の情報。対応する設定がある場合に記録 |
| `generation` | GDALの版、倍率、タイル生成方法と補間方法 |

[再開時の照合](../tools/pipeline_state.py)にはローカルの `inspect/pipeline.json` を使います。検査条件とGDALの版、原典と凡例のSHA-256、各工程の生成物のSHA-256を記録します。SHPでは属性・座標系・文字コードを含む関連ファイル、標準入力では選択した分割ファイルと配布情報も対象です。原典や変換条件が変われば[Step 1から再実行](usage.md#検査後と再実行)します。

工程をやり直すと、その工程以降の完了記録を無効にします。Step 4は旧タイルを除いてから生成中と記録し、中断時は同じ条件での再開を許します。Step 5は全PNGと参照するラスタを照合してから復号設定を書きます。完了記録のある出力ではPNG検査とPMTiles化の前にも、PNGとメタデータの追加・欠落・変更を調べます。

## 格子とズーム

### 1メッシュを1画素に対応させる

| 入力 | `RASTER_GRID=auto` での処理 | 例 |
|---|---|---|
| 標準入力の地域メッシュ | コードで分割数を確定。整数の行列番号から求めた格子外周を `-te` に渡し、浮動小数点の誤差による余分な行・列を避ける | 犀川の1 mm検証用データは3次メッシュの200分割 |
| 従来の地理座標系 | 頂点間の経緯度差を調べ、EPSG:4326の経緯度格子に `-tap` で合わせる | 宇治川の浸水深は経度0.225″ × 緯度0.150″ |
| メートル単位の投影座標系 | 元の座標系と入力全体の左下を維持し、`-te` で範囲を指定。`MESH_SIZE=auto` で軸に平行な正方格子の全頂点と原点・間隔を検査 | 名古屋市はEPSG:2449で浸水深5 m四方、継続時間25 m四方 |

投影入力では格子原点が間隔の整数倍でない場合も境界を保てます。格子状でないポリゴンに `MESH_SIZE` を明示した場合は指定解像度でラスタライズするため、1対1の対応は保証されません。`RASTER_GRID=geographic` は従来の経緯度格子との比較に使います。TileJSONの `bounds` はどの方式でも経緯度です。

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

### ズームの選び方

緯度 φ、256画素のタイルでズーム0の解像度を `res0 = 156543.033928 × cos(φ)` m/px とします。既定の最小ズームは9です。最大ズームはメッシュの一辺 `mesh`（m）を基に次の式で選びます。

```text
native = round(log2(res0 / mesh))
maxzoom = min(native + MAX_ZOOM_MARGIN, MAX_ZOOM_CAP)
```

既定の加算は3、上限は18です。北緯35°では5 mがズーム18、10 mが17、25 mが15になります。倍率を上げても原典の水深や時刻の精度は変わりません。

## 画素値とメタデータ

[産総研のグリッドPNGタイル仕様](https://gsj-seamless.jp/labs/datapng/gridpngtileSpec.html)に沿ってRGBに値を格納します。復号の前にアルファ値を検査します。0は値なし、255は有効です。RGBがすべて0でも、不透明なら数値の0（オフセット0の場合）になり得ます。

### 数値PNG

[encode_numeric.py](../tools/encode_numeric.py) が量 `v` と係数 `f`、オフセット `o` から `n = round((v - o) / f)` を求め、符号付き24ビット整数の上位からRGBに格納します。表現範囲は −8,388,608〜8,388,607 です。`tiles.json` の `datapng.numeric` に `factor`、`offset`、`unit` を記録します。

```text
high = r       (r < 128)
high = r - 256 (r >= 128)
v = (65536 × high + 256 × g + b) × factor + offset
```

標準入力の浸水深は既定で `factor=0.001` です。0.061 mなら整数61、RGBは (0, 0, 61) になります。青が1変わるだけで復号値が0.001 m変わります。また、1 cm刻みにした0.499 mは0.50 mになり、[原値と区分が異なる](validation.md#数値と区分の全ズーム比較)ことがあります。画像を可逆で保存しても、丸める前の桁は戻りません。

### パレットPNG

[rankdef.py](../tools/rankdef.py) が [`colors/*.json`](../colors/) から分類用SQL、`gdaldem color-relief` のカラーマップ、`legend.json` を生成します。量は下限を含み上限を含まない区間で分類します。元がコードならコードをそのまま使います。RGBは凡例内で一意にし、`65536 × r + 256 × g + b` から区分を引きます。

`nodata_rank` は既定で0です。有効コードに0があれば別の未使用コードにします。カラーマップは透明コードも数値順に並べます。`nv` を末尾に書くとNoDataの数値に展開された後で順序が崩れる場合があるため、例えば透明コード0には `0 0 0 0 0` を使います。

| ファイル | 内容 | 出典 |
|---|---|---|
| [`colors/water-depth-6rank.json`](../colors/water-depth-6rank.json) | 浸水深 6 ランク | 国土数値情報 浸水ランクコード ＋ 洪水浸水想定区域図作成マニュアル（第4版）図-7.2-1 |
| [`colors/water-depth-8rank.json`](../colors/water-depth-8rank.json) | 浸水深 8 ランク（詳細版） | 同マニュアル 図-7.2-2 / 表-7.2 |
| [`colors/flood-duration-7rank.json`](../colors/flood-duration-7rank.json) | 浸水継続時間 7 ランク | 国土数値情報 浸水継続時間ランクコード ＋ 同マニュアル 表-7.4 |
| [`colors/nagoya-depth.json`](../colors/nagoya-depth.json) | 名古屋市の浸水深 7 区分（m） | 市の洪水ハザードマップの区分、独自配色 |
| [`colors/nagoya-duration.json`](../colors/nagoya-duration.json) | 名古屋市の浸水継続時間 6 区分（分と推定） | 同上 |
| [`colors/nagoya-tsunami-start.json`](../colors/nagoya-tsunami-start.json) | 津波の浸水開始時間 9 区分 | 名古屋市の津波ハザードマップ、独自配色 |
| [`colors/ksj-hazard-area.json`](../colors/ksj-hazard-area.json) | 家屋倒壊等氾濫想定区域の区分 | 国土数値情報の危険区域区分コード、独自配色 |
| [`colors/mlit-flood-frequency.json`](../colors/mlit-flood-frequency.json) | 洪水の浸水頻度7区分 | 電子化ガイドラインの頻度コード、独自配色 |

### メタデータの引き継ぎ

[make_metadata.py](../tools/make_metadata.py) は `indicator.representation` で量・階級・区域を区別し、従来の `datapng.value_kind` は `depth` と `rank` に保ちます。標準入力では `mlit` に `guideline`、`role`、`field`、`division`、`epsg` を記録します。ファイル別の件数や検査の注意事項はローカルの `inspect/inputs.json` で確認できます。

## ビューワの実装

[地図の操作と地点照会](../viewer/src/main.ts)と[タイルの取得・復号](../viewer/src/layers.ts)を分けている。
MapLibre GL JS でレイヤーを表示し、クリック時には該当する最大ズームのタイルから画素を直接取得する。
レイヤーを切り替えた場合や再クリックした場合は、古い照会の結果を表示しない。

- `datasets.json` の順を重なり順として維持し、[地域と指標の整理](../viewer/src/catalog.ts)は一覧・検索用に行う。[パネル](../viewer/src/panel.ts)はPCでは左側、スマートフォンでは画面下部に表示する。
- [検索](../viewer/src/controls.ts)から選ぶと1層だけを表示する。一覧で重ねた場合は複数の `layer` をURLに記録し、再読込で復元する。
- パレットPNGはRGBから凡例を参照する。数値PNGは係数・オフセットに合わせて小数桁を表示する。
- 背景は国土地理院の最適化ベクトルタイル（PMTiles）と全国最新写真を切り替えられる。ハザードレイヤーは配信用にPMTiles（可逆WebP）、開発用にXYZ（PNG）を使う。
- ライト・ダークテーマと診断表示（`?debug`）を備える。

### 表示や照会で注意する点

- タイルのURLは `resolveTemplate()` で組み立てる。`new URL()` で中括弧をエンコードすると `{z}` などの置換が失敗する。
- Service Worker はオフラインキャッシュを持たない。初回の `controllerchange` での再読込を避けるため、登録前の `navigator.serviceWorker.controller` を確認する。
- `fitBounds` は `duration: 0` で実行し、アニメーション中にURLのハッシュ変更で表示位置が戻るのを防ぐ。
- 完全に透明なタイルは `--skip-blank` で省略する。描画時はPMTilesライブラリが未収録ラスターに返す `null` を空バッファに変換する。これでMapLibre GL JS 4が透明なタイルとして読み込みを完了する。
- 地点照会時はPMTiles内に該当座標がない場合や、XYZで404が返る場合は値なしとして扱う。通信・復号エラーは取得失敗と表示し、下層の値で代用しない。

## 開発と公開

開発用の `(cd viewer && npm run dev)` は `output/` を `/data` に割り当て、XYZを直接読みます。配信と同じ形式のローカルサイトを作るには次を実行します。

```bash
(cd viewer && npm ci && npm run build)
./scripts/build_site.sh
```

[build_site.sh](../scripts/build_site.sh) は `_site/` を作り直し、ビューワと `tiles.json` のある全タイルセットを収録する。
[pack_pmtiles.py](../tools/pack_pmtiles.py) が `output/<DATASET_ID>/tiles/{z}/{x}/{y}.png` を可逆WebPに変換し、レイヤー別に `_site/<DATASET_ID>.pmtiles` へ格納する。PNGとPMTilesはどちらもGitの管理対象外。

- 数値はRGBの各バイト、区分は凡例の色に意味がある。[PillowのWebP保存設定](https://pillow.readthedocs.io/en/stable/handbook/image-file-formats.html#webp)で `lossless=True` と `exact=True` を指定し、透明画素のRGBも保持する。全件を読み戻し、元のXYZ座標とRGBAに差があればビルドを停止する。
- [PMTiles](https://docs.protomaps.com/pmtiles/)のメタデータには、数値の係数・オフセット・単位または区分の凡例と出典を含める。`datasets.json` にも同じ情報を持たせ、レイヤー一覧の表示時に全ファイルの読み込みが発生しないようにする。
- 配信にはHTTP Rangeが必要。MapLibreの描画と地点照会で同じPMTilesインスタンスを使い、照会時は `getZxy` で最大ズームの画像を取得する。色空間変換を無効にして画素を読み、XYZと共通の式で復号する。

`_site/` には `inspect/` や `work/` を含めません。公開先を別に用意する場合は、ビューワ、一覧、対象PMTilesを同じ階層に置きます。例えば公開デモの1ファイルの先頭だけを要求し、応答が `206 Partial Content` で `Content-Range` が要求範囲と一致するかを確認できます。

```bash
curl -sS -D - -o /dev/null -r 0-15 https://shiwaku.github.io/hazardmap-tile-pipeline/ksj-flood-ujigawa.pmtiles
```

GitHub Pagesは[公開手順](deployment.md)で指定したReleaseのファイルを使います。ローカルで生成した全レイヤーが自動で公開されることはありません。

## 参考

- [産総研 データPNG](https://gsj-seamless.jp/labs/datapng/) / [グリッドPNGタイル](https://gsj-seamless.jp/labs/datapng/gridpngtile.html) / [仕様](https://gsj-seamless.jp/labs/datapng/gridpngtileSpec.html)
- [浸水想定区域図データ電子化ガイドライン（第5.1版）](https://www.mlit.go.jp/river/shishin_guideline/bousai/saigai/tisiki/syozaiti/pdf/e-guideline.pdf)
- [洪水浸水想定区域図作成マニュアル（第4版）](https://www.mlit.go.jp/river/shishin_guideline/pdf/manual_kouzuishinsui_1710.pdf)
- [国土数値情報 洪水浸水想定区域データ（河川単位）](https://nlftp.mlit.go.jp/ksj/gml/datalist/KsjTmplt-A31a-2025.html)
- [ハザードマップポータルサイト オープンデータ配信](https://disaportal.gsi.go.jp/hazardmapportal/hazardmap/copyright/opendata.html)
- [GDAL: gdal_rasterize](https://gdal.org/en/stable/programs/gdal_rasterize.html) / [gdaldem](https://gdal.org/en/stable/programs/gdaldem.html) / [gdal raster tile](https://gdal.org/en/stable/programs/gdal_raster_tile.html)
- [TileJSON 2.2.0 仕様](https://github.com/mapbox/tilejson-spec/tree/master/2.2.0)
