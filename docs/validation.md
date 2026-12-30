# 検証結果とテスト手順

[従来の洪水検証のWord版](validation.docx?raw=true)　[回帰テスト](#回帰テスト)　[生成タイルの検査](#生成タイルの検査)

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
| 最大ズームの有効画素数 | 1,664,964,425 | 40,096,086 |
| 最大ズームでの数値・区分・透過の不一致 | 0 件 | 0 件 |
| 生成枚数（各形式） | 39,318 枚 | 1,509 枚 |

### 位置と値の照合

1. 元の16,806,665メッシュの四隅を、拡大前の `value.tif` の画素境界と比較した。
2. 各メッシュの中心と周囲の計25地点、全420,166,625地点で数値と区分を照合した。数値の差は刻み幅の半分以内、区分は元の属性から求めた区分と一致した。
3. 最大ズームではXYZ画素の中心を元の座標系に戻し、各点の値・区分・透過を全画素で比較した。下位ズームでは子タイルの最近傍画素との対応を照合した。

修正前に元のメッシュ中心で別の値または透明になった件数は、浸水深1,297,689件、継続時間84,265件だった。
[格子を保持する修正](https://github.com/shiwaku/hazard-map-tile-pipeline/pull/10)後はいずれも0件だった。
地図上で境界付近をクリックすると、クリック位置と画素中心が別の区画に入ることがある。

### 2倍と20倍の比較

**名古屋市のデータでは既定の2倍で十分だった。** 同じラスタから縦横を2倍と20倍に拡大し、両形式・全ズームのPNGを比較したところ、81,654組すべてのファイルがバイト単位で一致した。
拡大前にメッシュの位置がずれていると、倍率を上げてもずれは残る。

### 単位と公開範囲

どちらも値の属性名は `max_dur`。継続時間の単位は配布属性に明記がないため、市の公式図と照合して分と判断した。
[名古屋市の設定例](usage.md#名古屋市の浸水継続時間を数値pngにする)では数値PNGに分をそのまま格納する。パレットPNGでも分に合わせたしきい値を使用した。

公開デモ用の設定には名古屋市の4レイヤーを含める。配信対象はビューワ、PMTiles、データセット一覧で、元のシェープファイル、XYZのPNGや中間生成物は含めない。
[全件照合の詳細（#7）](https://github.com/shiwaku/hazard-map-tile-pipeline/issues/7)と[倍率別の処理時間（#9）](https://github.com/shiwaku/hazard-map-tile-pipeline/issues/9)に検証条件を記録した。

### 可逆WebPのPMTilesと元PNGの比較

名古屋市の全ズームで、PMTilesから読み戻した81,654枚の座標と全画素のRGBAが元PNGと一致した。下表はPillow 11.1.0、libwebp 1.5.0、pmtiles 3.8.1での実測。PNGはファイルサイズの合計、PMTilesは索引とメタデータを含む。1 MBは100万バイト。

| レイヤー | 元PNG（MB） | PMTiles（MB） |
|---|---:|---:|
| 浸水深・数値 | 170.05 | 81.62 |
| 浸水深・区分 | 48.38 | 9.92 |
| 浸水継続時間・数値 | 9.85 | 4.81 |
| 浸水継続時間・区分 | 2.76 | 0.80 |
| 合計 | 231.04 | 97.15 |

## 宇治川・犀川の検証結果

[投影格子の修正時](https://github.com/shiwaku/hazard-map-tile-pipeline/pull/10)に、宇治川と犀川の[4構成](usage.md#設定例を選ぶ)で生成したPNG計8,477枚とTileJSONが修正前後で一致した。今回の変更ではTileJSONに指標と前提降雨を追加した。
[配布元と利用条件](../data/README.md)も参照。

| 設定名 | 入力属性 | メッシュ | 最大ズーム | PNG枚数 | 検査結果 |
|---|---|---:|---:|---:|---|
| `ksj-flood-ujigawa` | `A31a_205` | 5 m | 18 | 329 | 合格、6色中4色 |
| `ksj-duration-ujigawa` | `A31a_305` | 10 m | 17 | 112 | 合格、7色中3色 |
| `ishikawa-saigawa-numeric` | 浸水深 | 5 m | 18 | 4,018 | 合格、0.01〜6.41 m |
| `ishikawa-saigawa-palette` | 浸水深 | 5 m | 18 | 4,018 | 合格、8色中6色 |

宇治川は同じZIP内にある2種の入力（EPSG:6668）を使った。浸水深は1,547件、継続時間は1,125件。
頂点間隔はそれぞれ経度0.225″ × 緯度0.15″、経度0.45″ × 緯度0.3″。
犀川は同じ1,397,147件（EPSG:4612、経度0.2232″ × 緯度0.1512″）を2形式に出力した。

### 旧版での補間方法の比較

旧版のパレットPNGで最近傍法を使うと、出現した4色はすべて凡例内だった。
平均値を使うと351色のうち347色、163,963画素が凡例外となった。ズーム9〜18の全段で発生し、最大ズームだけで81,781画素に達した。
現行版では `near` または `nearest` を指定する。[格子とズームの設計](design.md#格子とズーム)を参照。

## 数値と区分の全ズーム比較

GDAL 3.13.4 で同じ原本から両形式を生成した。数値PNGを復号して凡例のしきい値で再分類し、原値から作ったパレットPNGと照合した。透明度の差は全画素で、区分の差は両方が不透明な画素で集計している。同一の地物が複数のズームと画素に現れるため、表の画素数は原本の件数とは異なる。

| 指標 | 刻み | 共通の有効画素 | 透明度の差 | 区分の差 |
|---|---:|---:|---:|---:|
| 名古屋市の浸水深 | 0.0001 m | 2,219,949,778 | 0 | 0 |
| 名古屋市の浸水継続時間 | 0.01分（推定） | 53,458,237 | 0 | 0 |
| 犀川の浸水深 | 0.01 m | 209,940,913 | 0 | 1,297,938 |
| 犀川の浸水深（検証用） | 0.001 m | 209,940,913 | 0 | 0 |

犀川は原本1,397,147件のうち8,636件が、1 cm刻みの丸めで境界を越える。例えば原値0.499 mは数値PNGでは0.50 mになるが、区分は原値から「0.3〜0.5m未満」に決まる。3組とも正の値から0への丸めは0件だった。区分差はPMTilesへの変換前に既に生じている。既存8構成のPNGは、同じ環境で[変更前](https://github.com/shiwaku/hazard-map-tile-pipeline/commit/116e1c31c30b0c28bd5967401bd1280a214cc5a0)と比較し計90,131枚すべてがバイト単位で一致した。

両形式の生成後、次のように比較する。透明度の差は失敗とする。`--strict` を付けると区分の差も失敗とする。犀川には公開用の刻みを保ちつつ、比較用に[1 mm刻みの別設定](../config/validation/ishikawa-saigawa-mm.conf.example)を用意した。

```bash
python3 tools/compare_tile_pairs.py output/nagoya-depth-numeric/tiles output/nagoya-depth-palette/tiles --strict
python3 tools/compare_tile_pairs.py output/nagoya-duration-numeric/tiles output/nagoya-duration-palette/tiles --strict
python3 tools/compare_tile_pairs.py output/ishikawa-saigawa-numeric/tiles output/ishikawa-saigawa-palette/tiles
./scripts/run_pipeline.sh config/validation/ishikawa-saigawa-mm.conf.example
python3 tools/compare_tile_pairs.py output/ishikawa-saigawa-mm/tiles output/ishikawa-saigawa-palette/tiles --strict
```

[津波・震度・河岸浸食の照合結果](hazard-indicators.md#原典と画素を照合した結果)では、原典の中心・代表点とラスタライズ後の値、最大ズームでの値を比較した。

## 回帰テスト

[READMEの実行環境](../README.md#準備)に Node.js 22.6 以上を追加する。
リポジトリのルートで次のコマンドを実行する。依存パッケージのインストール後、回帰テストは外部データを取得しない。

```bash
(cd viewer && npm ci)
python3 tests/test_design_rainfall.py -v
python3 tests/test_indicators.py -v
python3 tests/test_projected_grid.py -v
python3 tests/test_pmtiles.py -v
python3 tests/test_pages_tiles.py -v
node --experimental-strip-types --test tests/viewer.test.mjs
```

- [前提降雨](../tests/test_design_rainfall.py)は、地域別降雨表の全件、補間と範囲外、面積不明、上限を超えても公表値を維持することを検査する。
- [指標の検査](../tests/test_indicators.py)は、座標列の除外、複数候補、しきい値の前後、未定義コード、値の範囲と丸め、重複区域、消える区域、空タイルセットと全透明を確認する。
- [格子と変換のテスト](../tests/test_projected_grid.py)は、5 m・25 mの合成格子で Step 1〜5 を通し、最大ズームの全画素と低ズームの対応を確認する。原点のずれ、座標系の指定、経緯度格子への切替、異なる格子・座標系の混在も対象とする。整数の時間、0と未到達とNULL、透明コードの重なり、元の格子とずれた細かい格子への変換も確認する。
- [PMTilesの変換テスト](../tests/test_pmtiles.py)は、透明画素を含むRGBA、収録位置、未収録タイル、重複タイル、数値の係数と凡例を確認する。
- [公開用ファイルのテスト](../tests/test_pages_tiles.py)は、対象の絞り込み、欠落・改変・一覧の不一致の検出を確認する。実データを使う検証は[データ更新時](deployment.md#データを更新する)に行う。
- [ビューワのテスト](../tests/viewer.test.mjs)は、表示精度、有効な0と透明画素の区別、URLでのレイヤー選択、XYZとPMTilesの最大ズームでの地点照会を確認する。

## 生成タイルの検査

[サンプルの変換](../README.md#サンプルを変換する)後、次のようにタイルのディレクトリを指定する。Pillow と NumPy が必要。

```bash
python3 tools/validate_tiles.py output/ksj-flood-ujigawa/tiles
```

[検査ツール](../tools/validate_tiles.py)は全ズームを走査し、0枚、全透明、半透明画素、パレットPNGの凡例外の色、数値PNGの復号値域を調べる。
`判定: PASS` はこの検査に合格したことを示す。原本と画素の位置が合うかは、[名古屋市での検証](#名古屋市での検証)のように別途照合する。
