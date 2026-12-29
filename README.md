# hazard-map-tile-pipeline

ハザードマップのポリゴンデータから、**パレットPNG**（色で区分を表示）または**数値PNG**（地点の値を取得）のXYZタイルを生成します。

[公開デモ](https://shiwaku.github.io/hazard-map-tile-pipeline/)　[設定例](docs/usage.md)　[地図で見る](docs/usage.md#地図で見る)

## 準備

Bash 4 以上で、リポジトリのルートから実行します。Conda を使う場合は、初回に次の環境を作成します。

```bash
conda create -n hazard-tiles --override-channels -c conda-forge \
  python=3.12 gdal=3.13.4 libgdal-core=3.13.4 numpy
conda activate hazard-tiles
```

## サンプルを変換する

高知県・宇治川の浸水深データを取得して、パレットPNGを生成します。

```bash
conf=config/ksj-flood-ujigawa.conf.example
./scripts/00_fetch_data.sh "$conf"
./scripts/run_pipeline.sh "$conf"
```

出力先は `output/ksj-flood-ujigawa/tiles/` です。

## 手元のデータを変換する

1. `data/sample/` を作成し、公開データのシェープファイル一式または GeoJSON を置きます。
2. [設定テンプレート](config/sample.conf.example)を `config/sample.conf` にコピーし、`VALUE_FIELD` に読み取る属性名を指定します。
3. 作りたいタイルに合わせて、次の設定を変更します。

| 出力 | `TILE_TYPE` | 設定する項目 |
|---|---|---|
| パレットPNG | `palette` | `RANK_DEF` に[凡例ファイル](colors/)を指定 |
| 数値PNG | `numeric` | `NUM_UNIT` に単位、`NUM_FACTOR` に刻み幅を指定 |

区分コードだけのデータはパレットPNGで出力します。実数値はどちらの形式でも出力できます。

```bash
./scripts/run_pipeline.sh config/sample.conf
```

`output/sample/tiles/` に `{z}/{x}/{y}.png` と `tiles.json` が生成されます。パレットPNGには `legend.json` も付きます。

[データの出典と利用条件](data/README.md)　[開発資料](docs/)　[ライセンス](LICENSE)
