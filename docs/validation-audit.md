# Issueの優先順位とタイル検証の不足点

2027年1月2日調査　[対象の main（f4fbc5b）](https://github.com/shiwaku/hazardmap-tile-pipeline/commit/f4fbc5b3349c18e239a853d1fe573dc3e70649f2) · [公開版 tiles-2026-12-30.1](https://github.com/shiwaku/hazardmap-tile-pipeline/releases/tag/tiles-2026-12-30.1)

**調査時点の最優先は、複数ファイルの結合で小数が失われる [#16](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/16) です。** 原典の検査、PNG検査、可逆WebPとの全画素照合をすべて通過しても、変換の途中で値が変わる。今回の再現は合成データによる。手元で照合した公開版8レイヤーにこの異常は見つからなかった。

## 追加検証（2027年1月2日）

以下の調査記録は `f4fbc5b` の結果です。その後の検証で、さらに2点を再現しました。

- [#20](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/20) に、一直線上の頂点からなるポリゴンが修復時に線に変わる事例を追加。変換前後の件数は同じでも、原値2.50がラスタから消えました。[変換後の件数と面積](../tools/check_prepared.py)を照合します。
- [#22](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/22) を優先度「中」で起票。日本語の列名を使い、指定なしのCP932と `.cpg` 付きのUTF-8を混在させました。SHPごとに文字コードを決めて変換まで引き継ぐと、両順序とも1.50と2.50が各255件残りました。

[宇治川の原典と固定版の追加照合](validation.md#宇治川の全セルと最大ズームを照合する)では2層の全92,796セルと最大ズームの52,625,408画素を検査し、原典との不一致はありませんでした。継続時間の一時コピーから `17/114128/52552` を除くと、4,060画素の欠落を検出しました。

修正後の[回帰テスト](validation.md#回帰テスト)では、WindowsのGit Bash、Python 3.12、GDAL 3.13.2でPython 79件とビューワ8件が合格しました。公開用の8層は一時フォルダーで収録し直し、一覧とSHA-256が固定版と一致しました。

公開デモの旧パス `/hazard-map-tile-pipeline/` はHTTP 404を返したため、5ファイルの14か所を現行の `/hazardmap-tile-pipeline/` に修正しました。配信中の `datasets.json` は固定版とSHA-256・掲載順が一致し、全8層の先頭127バイトをHTTP 206で取得してPMTiles v3のヘッダーを確認しました。

READMEの8つのレイヤー指定を[ビューワ](../viewer/src/layers.ts)の `loadDatasets` に渡すと、いずれも指定した1層だけが選択されました。各層の[検査地点](../config/pages-layers.json)2点を `readPixel` で照会し、HTTP 206の応答28件を確認しました。最大ズームのタイル座標・画素位置、当該WebPのSHA-256、RGBAと `popupHtml` の値・区分が16件とも固定版と一致しました。Node.jsで実行し、ブラウザの画像復号とCanvasによる画素取得はPillowで代替しています。

[津波・震度・河岸浸食](hazard-indicators.md#原典と画素を照合した結果)も原典から再生成し、14,667枚のPNGとPMTilesで座標・RGBAが一致しました。拡大前ラスタと最大ズームの両方で、3,313,386件の値違い・透明化・想定外の重複は各0件です。津波の既知の同値重複1組を確認しました。これは配布された座標系に基づく照合で、測地系の妥当性は引き続き確認が必要です。

## GitHubの対応状況（2027年1月2日）

| 状態 | Issueと現状 | 対応内容 |
|---|---|---|
| 継続 | [#8 タイル化対象の拡張](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/8) はオープン。[PR #13](https://github.com/shiwaku/hazardmap-tile-pipeline/pull/13) で指標・単位・欠損の扱いを実装し、津波の浸水開始時間・震度・河岸浸食を検証。[PR #15](https://github.com/shiwaku/hazardmap-tile-pipeline/pull/15) で標準メッシュに対応 | [受入条件](hazard-indicators.md)と検証済みの範囲、下記7件の着手順を反映した。要件整理の完了とデータごとの公開判断を分ける。全候補の公開は元のIssueの範囲外 |
| 完了 | [#6 前提降雨](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/6) は完了。参照表、再抽出、設定、警告、配信・表示、[手順](usage.md#前提降雨を記録する)は実装済み | 表はIssue案の1,184行から原典どおり2,184行になり、面積の記載がない場合は `null` とした経緯を記録してクローズした。想定規模の矛盾検知は [#21](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/21) に分けた |
| 維持 | [#7 名古屋市の原典照合](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/7)・[#9 拡大倍率の比較](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/9) は完了済み | 再オープンは不要。格子・GDAL・倍率を変更したときは[既存の検証結果](validation.md)と比較する |

## 次のタイル更新前に追加する検査

同じ位置・同じ入力値なら、ファイルの順番や中断の有無で読める値が変わらないことを確認する。以下の異常例はいずれも現状の検査を通過した。

| 優先度・Issue | 再現した事象 | 修正後に合格とする条件 |
|---|---|---|
| 最優先 [#16](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/16) | **整数列と実数列の混在**。隣接する2つのSHPを `VALUE_KIND=quantity` で結合。整数列が先だと、[Step 2](https://github.com/shiwaku/hazardmap-tile-pipeline/blob/f4fbc5b3349c18e239a853d1fe573dc3e70649f2/scripts/02_prepare.sh#L41) の追記時にGDALが警告し、0.75の239件すべてが0になった。有効件数は510件のまま。逆順なら239件とも保持 | 属性の型を結合前に決め、両順序で0、0.75、1の件数が32、239、239になるか、精度を保てない入力を明示的に拒否する。準備後の値と最大ズームの復号値を原典に照らす |
| 高 [#17](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/17) | **途中再開で値と設定が分離**。従来入力で係数0.01を0.001に変えて[Step 5](https://github.com/shiwaku/hazardmap-tile-pipeline/blob/f4fbc5b3349c18e239a853d1fe573dc3e70649f2/scripts/05_make_metadata.sh#L27) だけ再実行すると原値1.50が0.15と読める。別の試験では原値を1.50から2.50に更新して [`RESUME=true`](https://github.com/shiwaku/hazardmap-tile-pipeline/blob/f4fbc5b3349c18e239a853d1fe573dc3e70649f2/scripts/04_make_tiles.sh#L59) で再実行すると旧タイルが残った | 入力、設定、凡例と中間生成物の対応を記録。変更後の再利用を停止し、同一条件なら中断からの再開結果と新規生成結果を全座標・RGBA・復号設定で一致させる。現状は[手順どおり](usage.md#検査後と再実行)変更時に再開を無効にしてStep 1から実行する |
| 高 [#18](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/18) | **最大ズーム欠落・位置違い**。ズーム1〜2を宣言し、ズーム1だけを収録しても[PNG検査](https://github.com/shiwaku/hazardmap-tile-pipeline/blob/f4fbc5b3349c18e239a853d1fe573dc3e70649f2/tools/validate_tiles.py#L107)、[PMTiles化](https://github.com/shiwaku/hazardmap-tile-pipeline/blob/f4fbc5b3349c18e239a853d1fe573dc3e70649f2/tools/pack_pmtiles.py#L79)、[公開準備](https://github.com/shiwaku/hazardmap-tile-pipeline/blob/f4fbc5b3349c18e239a853d1fe573dc3e70649f2/tools/pages_tiles.py#L87)が成功。ズーム2のタイルを範囲外に移しても同様。[地点照会](https://github.com/shiwaku/hazardmap-tile-pipeline/blob/f4fbc5b3349c18e239a853d1fe573dc3e70649f2/viewer/src/layers.ts#L254)の対象位置は未収録になった | 最大ズームの有効画素、宣言と実収録のズーム、座標と地理範囲の交差、原典から選んだ既知の地点を照合する。完全透明タイルの省略は許容し、既知の有効地点の欠落を失敗させる |
| 高 [#19](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/19) | **公開するファイルの取り違え**。一時コピーで宇治川の浸水継続時間を浸水深のファイル名に変更すると、[公開準備・照合](https://github.com/shiwaku/hazardmap-tile-pipeline/blob/f4fbc5b3349c18e239a853d1fe573dc3e70649f2/tools/pages_tiles.py#L55)が成功して別指標のまま一覧に載った | ハッシュを固定する前に、レイヤーIDごとの期待する指標・単位・形式と実ファイルを突き合わせる。入れ替えた組を拒否し、登録済みファイルのハッシュ検査も残す |

## 入力の追加・変更時に確認すること

| 項目 | 今回確認した不足 | 追加する検証 |
|---|---|---|
| 重複と地物の消失（優先度 中）[#20](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/20) | 同一位置の量1.50と2.50は後のファイルが勝ち、逆順で結果が変わる。別のSHPでは値2.50・図形なしの1件を含む256件が有効と判定され、ラスタには255件しか残らなかった | 標準メッシュの重複拒否、`category` の[重複・消失検査](../tools/check_category_coverage.py)に加え、従来の量・階級でも図形なしと競合を報告し、採用規則がなければ保留する。[原典照合](https://github.com/shiwaku/hazardmap-tile-pipeline/blob/f4fbc5b3349c18e239a853d1fe573dc3e70649f2/tests/check_hazard_samples.py#L75)で同値の重複は現在集計のみ。想定外の重複を失敗とし、根拠のある例外を区別する |
| 対象ファイル（優先度 中）[#20](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/20) | SHPとGMLを混在させると[入力検査](https://github.com/shiwaku/hazardmap-tile-pipeline/blob/f4fbc5b3349c18e239a853d1fe573dc3e70649f2/tools/inspect_inputs.py#L39)は有効510件を数え、[変換時の列挙](https://github.com/shiwaku/hazardmap-tile-pipeline/blob/f4fbc5b3349c18e239a853d1fe573dc3e70649f2/scripts/lib/common.sh#L198)はSHPの255件だけを採用した。GMLは[手順書](usage.md#従来のポリゴン入力)で事前変換の対象 | 対象外形式を検査時に明示。検査済みファイルの一覧・有効件数と変換対象を照合し、一部だけの変換を検出する |
| 指標と前提降雨（優先度 中）[#21](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/21) | `SCENARIO=計画規模` と `FORCING_SCENARIO=想定最大規模` が警告なしで同居した。津波の `CASE001_TIME.CSV` の浸水開始時間を、設定で「浸水継続時間」と表示できた | [前提降雨](https://github.com/shiwaku/hazardmap-tile-pipeline/blob/f4fbc5b3349c18e239a853d1fe573dc3e70649f2/tools/design_rainfall.py#L81)とレイヤーの想定条件、[標準入力の選択列](https://github.com/shiwaku/hazardmap-tile-pipeline/blob/f4fbc5b3349c18e239a853d1fe573dc3e70649f2/tools/mlit_input.py#L255)と表示名・時間の起点を突き合わせる。表記の違いを許容しつつ、意味の矛盾は確認対象にする |
| 文字コード（優先度 中）[#22](https://github.com/shiwaku/hazardmap-tile-pipeline/issues/22) | WindowsのGit BashとOSGeo4Wでは、犀川の従来入力でDBFの自動判定に失敗。CP932を明示すると再生成できた | [文字コード判定](https://github.com/shiwaku/hazardmap-tile-pipeline/blob/f4fbc5b3349c18e239a853d1fe573dc3e70649f2/scripts/lib/common.sh#L159)を日本語の列名・パス、複数SHP、`.cpg` の有無で試す。新しい原典ではZIPの版と展開対象も記録し、旧ファイル混入を確認する |

## 新しいレイヤーの公開判断

名古屋市の津波・震度は配布された測地系の妥当性、震度は階級に直すときの端数処理、津波の最大浸水深は同じ形状の異なる値の採用条件を先に確認する。液状化は負値の定義が分かるまで保留する。市独自の高潮・内水・ため池は、単位、時刻の起点、対象水深、未到達の表現を原典ごとに確認する。[現在の検証範囲](hazard-indicators.md#別仕様の実データで確認した範囲)と[標準形式への対応](mlit.md#対象ファイル)を分けて扱う。

## 調査時点の実測と限界

- **回帰テスト**　Windows、Git Bash、Python 3.12、GDAL 3.13.2、Node.js 24.22.1でPython 50件、ビューワ7件が合格。CIのGDAL 3.13.4とは異なる。上記の再現例は既存57件の外で実施した。
- **公開版の照合**　手元にある固定版の一覧とPMTiles計9ファイルで[設定](../config/pages-tiles.json)のSHA-256が一致。全8レイヤーでIDと指標・単位・形式、一覧と各アーカイブのメタデータ、最大ズームの有効画素を確認した。全90,131枚で座標、サイズ、可逆WebP形式、透過を検査し、レイヤーの地理範囲と交差しないタイルは0枚だった。
- **PNGとの比較**　名古屋市4層は既存PNG 81,654枚、犀川・宇治川4層は公開原典から再生成した8,477枚と、座標・RGBAがすべて一致。後者の古いローカルPNGには差があったため、現行設定で再生成して判定した。
- **犀川の原典照合**　公開版の最大ズーム18で1,397,147メッシュの中心を数値・区分それぞれと照合。数値の許容差0.005 m超過、原値で決めた区分との違い、透明化、同一画素への重複はすべて0件。1 cm刻みの数値を再分類すると[既知の8,636件](validation.md#数値と区分の全ズーム比較)が境界を越えた。
- **前提降雨**　保存済みの原典PDFから[再抽出](../tools/fetch_design_rainfall.py)した2,184行が同梱CSVとバイト単位で一致。犀川・宇治川の4層は想定規模が一致し、複数河川をまとめた名古屋市の4層は単一の前提降雨を設定していない。
- **未確認**　今回、名古屋市の洪水原典からの再生成、宇治川・名古屋市の全地物と公開版の直接照合、配信中のPagesでの実ブラウザ操作は行っていない。新しい災害種別の公表仕様も再調査の対象外とした。

### 合成データでの再現手順

[投影格子テスト](../tests/test_projected_grid.py)の `make_grid` を使い、作業用ディレクトリでEPSG:2449、5 m、16×16、欠損1件のSHPを作る。属性は `measure`、左端の列は0、残りは下表の値とする。出力は `VALUE_KIND=quantity`、`TILE_TYPE=numeric`、`NUM_FACTOR=0.01`、ズーム17〜18。各試験は独立した出力先で行う。

| 試験 | a.shp | b.shp または操作 | 観察する場所 |
|---|---|---|---|
| 型の混在 | 原点 (−25000, −95000)、整数1 | 原点 (−24920, −95000)、実数0.75。ファイル名だけを交換して再試行 | `inspect/inputs.json` の有効数、`work/prepared.gpkg` の `_value` 別件数、`work/value.tif`、最大ズームの復号値 |
| 重複 | 同じ原点、実数1.50 | aと同じ原点、実数2.50。順番を反転 | ラスタの有効画素数と残った値 |
| 係数変更 | 実数1.50 | 生成後に係数を0.001として `--from 5` | `tiles.json` の係数と同じ画素の復号値 |
| 中断再開 | 実数1.50 | 同じIDで原値を2.50に変更し、`RESUME=true` で全工程を実行 | ラスタの最大値2.50とタイルの最大値1.50の差 |

この表の各例で `validate_tiles.py` は成功し、`pack_pmtiles.py` の全画素照合と `pages_tiles.prepare` による一時フォルダへの収録も通った。公開設定の変更・アップロードは行っていない。
