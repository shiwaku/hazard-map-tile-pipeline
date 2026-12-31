# 開発時の指針

[README](README.md)から利用手順、[資料一覧](docs/README.md)から仕様・検証・公開手順を参照する。処理の単位は **1つの原典・想定条件・指標で1レイヤー**。入力の意味、地理的な位置、画素値の復元性を分けて検証する。

## データの取り扱い

- 実データの検証には公開データだけを使う。業務で受領したデータ、顧客提供資料、案件固有の仕様・実測値・名称はコード、設定例、文書、テスト、コミットメッセージに含めない。知見は公開資料か合成データで再現する。
- 取得した原典とZIPは `data/`、中間生成物とタイルは `output/`、ローカル配信用のファイルは `_site/` に置く。これらの生成物、PMTiles、個別の `config/**/*.conf` をコミットしない。共有するのは設定例 `*.conf.example` と[検算用の参照表](data/reference/design_rainfall.csv)など、管理対象を明示したファイルに限る。
- [出典・利用条件](data/README.md)を確認し、原典と加工内容を `ATTRIBUTION` に記録する。検証用の `config/validation/` と[公開するレイヤー](config/pages-tiles.json)を区別する。新規入力への対応とデータの公開は別々に行う。

## 変更箇所を選ぶ

| 変更内容 | 主な実装と確認先 |
|---|---|
| 標準ファイルの種類・指標・単位・空欄 | [mlit_tables.py](tools/mlit_tables.py) と[対応ファイル一覧](docs/mlit.md#対象ファイル) |
| メッシュコードと四隅、分割数・格子間隔 | [mlit_mesh.py](tools/mlit_mesh.py) と[標準入力テスト](tests/test_mlit.py) |
| 原典の選択、測地系、分割SHP、重複 | [mlit_input.py](tools/mlit_input.py) |
| 属性候補、全件検査、格子、ズーム | [inspect_inputs.py](tools/inspect_inputs.py) と[指標の受入条件](docs/hazard-indicators.md) |
| 設定・実行順序 | [common.sh](scripts/lib/common.sh)、[run_pipeline.sh](scripts/run_pipeline.sh)、[標準設定](config/mlit.conf.example)、[ポリゴン設定](config/sample.conf.example) |
| 数値と凡例、配信用の属性 | [encode_numeric.py](tools/encode_numeric.py)、[rankdef.py](tools/rankdef.py)、[make_metadata.py](tools/make_metadata.py)、[colors/](colors/) |
| 可逆WebPと配信 | [pack_pmtiles.py](tools/pack_pmtiles.py)、[pages_tiles.py](tools/pages_tiles.py)、[公開手順](docs/deployment.md) |

## 入力の意味を保つ

1. 洪水・内水・高潮・津波の対象メッシュは[電子化ガイドライン第5.1版に基づく標準入力](docs/mlit.md)を優先する。`MLIT_FILE` と `HAZARD_TYPE` で原典を確定する。対象外の表や想定規模の違うファイルを自動的に加えない。標準入力で検査に失敗した場合に従来の属性推定へ切り替えない。
2. メッシュコードと四隅を全件照合する。分割版のファイル間も含め、同一コードの再登録を許可しない。確認後にコードから再構成したメッシュを `inspect/mlit.gpkg` に保存し、Step 2でこのファイルだけを使う。旧測地系の互換入力と第5.1版への適合を混同しない。
3. 国土数値情報 A31a や自治体独自のポリゴンは `MLIT_FILE` を空にして扱う。`A31a_205`、`A31a_305`、`A31a_405` はそれぞれ浸水深、継続時間、区域のコード。区分から実数値を推定しない。従来の量や階級で重なる地物は原典の採用条件を先に確認する。
4. `auto` の判定はStep 1の `inspect/inputs.json` に集約する。属性推定に使う先頭20万件までの標本と、`files[].checked` の全件検査を区別する。標本のNULL数を全件数から引き算しない。原典や設定の変更後は検査からやり直す。
5. `quantity` は数値またはしきい値による区分、`rank` と `category` はパレットだけを許可する。時刻の起点、単位、推定の有無、有効な0、未到達、欠損を区別する。`category` では内部重複とラスタライズ時に消える地物を検出する。

## 格子と画素値を保つ

- [格子の決め方](docs/design.md#格子とズーム)に従う。標準メッシュでは整数の行列番号から外周を決める。投影格子では元の座標系と原点を保ち、[align_xyz.py](tools/align_xyz.py) で最大ズームの画素に合わせる。TileJSONの範囲は経緯度にする。
- Step 2で対象列を `_value` にそろえ、量の区分化は丸める前に行う。`-makevalid` の失敗時には追記途中のGeoPackageを使い回さず、全入力をまとめて再処理する。
- 拡大、最大ズーム、下位ズーム、ビューワの描画は最近傍法で統一する。平均・線形補間・バンド別の最頻値は、原典にない色や値を作る。原点のずれは拡大倍率を上げても解消しない。
- RGBは区分ごとに一意にする。`gdaldem` の透明コードは数値順に入れ、末尾に `nv` を足さない。数値は符号付き24ビット整数で、係数・オフセット・単位を併せて保持する。アルファ0を欠損として扱い、不透明な0を残す。
- PMTilesには可逆WebPを収録する。`lossless=True` と `exact=True` で透明画素のRGBも残し、全座標・RGBAを元PNGと照合する。[丸めで生じる区分差](docs/validation.md#数値と区分の全ズーム比較)は圧縮前に確認する。

## 実装時の注意

- Bashは `set -euo pipefail` を前提にする。既定値は `load_config()` にまとめ、対応する設定例と[操作手順](docs/usage.md)も更新する。ファイル名に空白や日本語があるため、シェルでの入力列挙にはNUL区切りを使う。
- ZIPのUTF-8フラグはエントリごとに調べる。指定のない日本語DBFではCP932を考慮する。CSVのUTF-8・CP932判別とSHPの `.cpg`・DBFの扱いを切り分ける。
- GDALのDatasetを変数またはコンテキストマネージャーで保持する。`gdal.Open(path).GetRasterBand(1)` のようにDatasetが先に解放される書き方を避ける。
- [ビューワ](viewer/src/layers.ts)での地点照会は最大ズームの画素を使う。XYZの404とPMTilesの未収録座標は値なし、PMTilesの通信・復号失敗はエラーとする。表示変更後に古い照会結果を反映しない。
- XYZのURLテンプレートは `resolveTemplate()` で解決し、`{z}` などをパーセントエンコードしない。背景地図にもPMTilesのプロトコル登録が必要。地図作成前にハッシュを確認し、`fitBounds` は `duration: 0` とする。Service Workerの初回制御開始時に無条件で再読み込みしない。

## 変更後の確認

1. [回帰テスト](docs/validation.md#回帰テスト)を実行する。標準ファイルを追加するときは正常系、誤った水害や列、欠損、重複、位置の不一致を合成データで試す。
2. タイルに関係する変更は必ず `python3 tools/validate_tiles.py output/<ID>/tiles` を通す。実データでは[原典の値と位置](docs/validation.md#標準入力の検証)を別途照合する。ビューワ変更時は地点照会のテストに加え、実際の描画とクリック結果も確認する。
3. 実データの取得、タイル生成、全画素照合は手元で行う。PRでは小さな合成データと同梱の参照表を使う。公開時は検証済みのReleaseをタグとSHA-256で固定し、Pagesで再利用する。
