# ハザードマップビューワ

生成したタイルを地図に重ね、選んだ地点の数値や区分を表示します。PCでは左側のパネル、スマートフォンでは画面下の「レイヤー」「凡例」から操作できます。[検索・レイヤーの切り替え・地点照会の使い方](../docs/usage.md#レイヤーと地点の操作)を参照してください。

## 手元で動かす

Node.js 22 と npm を使います。リポジトリのルートから実行します。

```bash
(cd viewer && npm ci && npm run dev)
```

開発サーバーが `output/<ID>/tiles/tiles.json` を探して一覧を作り、XYZのPNGを直接表示します。[サンプルの変換方法](../README.md#サンプルを変換する)も参照してください。配信用のビルドは `(cd viewer && npm run build)` で作ります。`viewer/dist/index.html` と同じ階層に置く配信データの構成は[公開手順](../docs/deployment.md#ビューワだけを更新する)を参照してください。

## ブラウザ検査

[公開用に固定した版](../config/pages-tiles.json)の `datasets.json` と全PMTilesを用意し、SHA-256と一覧の順序を検査してから、ビルド済みの画面をChromiumで操作します。開発用のXYZや元のシェープファイルは不要です。

```bash
(cd viewer && npm ci && npm run build)
python3 tools/pages_tiles.py install viewer/dist
(cd viewer && npx playwright-core install chromium)
(cd viewer && npm run test:browser -- dist)
```

- `install` はPython 3.11以上とGitHub CLIを使います。手元に固定版があればこの手順を省き、最後の `dist` に `viewer/` からの相対パスか絶対パスでそのフォルダを指定できます。
- Chromiumを別途用意した場合はブラウザのインストールを省き、環境変数 `CHROMIUM_PATH` に実行ファイルを指定できます。
- 既定の検査では外部通信を遮断します。PCとスマートフォン相当の画面でレイヤーの検索、切り替え、重ね合わせ、URLの復元、凡例、不透明度、地点照会、出典表示を確認します。全層の[検査地点](../config/pages-layers.json)の値とRGBAを `viewer/test-results/values.json` に、画面を `viewer/test-results/offline/` に保存します。
- `npm run test:browser -- dist --basemap` では国土地理院の背景地図を読み込み、代表地点の検査と撮影を行います。画面は `viewer/test-results/` に保存します。

## ライセンス

ビューワのコードは [MIT License](LICENSE) です。画面の構成や操作は[道路施設マップ](https://github.com/shiwaku/mlit-road-structures-converter/tree/main/viewer)を参考にしています。地図スタイル、参照したコード、同梱ライブラリの[権利表記](public/third-party-notices.txt)と、原典・生成タイルの[利用条件](../data/README.md)も参照してください。
