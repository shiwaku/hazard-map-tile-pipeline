import maplibregl from 'maplibre-gl'
import { Protocol } from 'pmtiles'
import 'maplibre-gl/dist/maplibre-gl.css'

import license from '../LICENSE?raw'
import { getBasemapStyle, type Basemap } from './basemap'
import { backgroundControl, el, initIcons } from './controls'
import { icon } from './icons'
import { type DatasetDef, esc, loadDatasets, popupHtml, rasterLayer, readPixel } from './layers'
import { layerPanel, panelControl, showPage } from './panel'
import { applyThemeAttr, initialTheme, type Theme } from './theme'
import './style.css'

initIcons()
el('license').textContent = license
el('build-ver').textContent = `ビルド ${__BUILD_TIME__}`

// タイル成果物の置き場。dev では vite の middleware が ../output を /data に見せる。
// 本番（serve.sh / 静的ホスティング）では index.html と同じ階層に各データセットが並ぶ。
const DATA_BASE = import.meta.env.VITE_DATA_BASE ?? (import.meta.env.DEV ? '/data' : '.')

let theme: Theme = initialTheme()
let base: Basemap = 'pale'
applyThemeAttr(theme)

const mobile = window.matchMedia('(max-width: 760px)')
const params = new URLSearchParams(location.search)
const DEBUG = params.has('debug')
// hash:true の Map は初期化直後に自分で location.hash を書く。そのため
// 「URL で位置が指定されていたか」は Map を作る前に控えておく必要がある
// （後から読むと常に hash 有りになり、データ範囲への自動フィットが働かない）。
const HAD_HASH = location.hash.length > 1

// 背景の地理院地図と公開用のハザードレイヤーでPMTilesを共有する。
const protocol = new Protocol()
maplibregl.addProtocol('pmtiles', async (request, controller) => {
  const response = await protocol.tile(request, controller)
  // 未収録のラスターは pmtiles 3.2 が null を返す。MapLibre 4 では null のままだと
  // 読み込みが完了しないので、透明画素として扱われる空バッファに変換する。
  // 通信・復号の例外はそのまま伝え、地点照会の結果にも手を加えない。
  return response.data === null ? { ...response, data: new ArrayBuffer(0) } : response
})

const map = new maplibregl.Map({
  container: 'map',
  style: getBasemapStyle(base, theme),
  center: [139.74, 35.68],
  zoom: 9,
  // 地図位置を URL の #ズーム/緯度/経度 に反映（共有・リロード時の位置維持）
  hash: true,
  attributionControl: false,
  locale: {
    'GeolocateControl.FindMyLocation': '現在地を表示',
    'GeolocateControl.LocationNotAvailable': '現在地を取得できません',
    'NavigationControl.ResetBearing': '北を上に戻す',
    'NavigationControl.ZoomIn': '拡大',
    'NavigationControl.ZoomOut': '縮小',
  },
  maxTileCacheSize: mobile.matches ? 48 : undefined,
  pixelRatio: mobile.matches ? Math.min(window.devicePixelRatio || 1, 2) : undefined,
})
map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), 'bottom-right')
const locate = new maplibregl.GeolocateControl({
  positionOptions: { enableHighAccuracy: true }, trackUserLocation: true, showUserLocation: true,
})
map.addControl(locate, 'bottom-right')
map.addControl(new maplibregl.ScaleControl(), 'bottom-left')
locate.on('error', () => notify('現在地を取得できませんでした'))
const fit = document.createElement('button')
fit.id = 'fit'
fit.title = '表示中のレイヤーの範囲へ'
fit.setAttribute('aria-label', fit.title)
fit.innerHTML = icon('expand')
fit.disabled = true
fit.onclick = () => {
  if (el('app').dataset.view === 'point') showPage('layers', !mobile.matches)
  fitTo(visibleDatasets())
}
map.getContainer().querySelector('.maplibregl-ctrl-geolocate')!.parentElement!.prepend(fit)
new ResizeObserver(() => map.resize()).observe(map.getContainer())

let toastTimer = 0
function notify(message: string) {
  const toast = el('notice')
  toast.textContent = message
  toast.hidden = false
  window.clearTimeout(toastTimer)
  toastTimer = window.setTimeout(() => { toast.hidden = true }, 2800)
}

// ---- 診断（?debug で画面表示） ----
const diagLog: string[] = []
let ctxLostCount = 0
let hudEl: HTMLElement | null = null
function diag(msg: string): void {
  const line = `${new Date().toISOString().slice(11, 19)} ${msg}`
  diagLog.push(line)
  if (diagLog.length > 8) diagLog.shift()
  // eslint-disable-next-line no-console
  console.log('[diag]', line)
  renderHud()
}
function renderHud(): void {
  if (!DEBUG || !hudEl) return
  const rows = DATASETS.map((d) => `${esc(d.id)}: ${d.on ? 'on' : 'off'}`).join('<br>')
  hudEl.innerHTML =
    `<b>build ${__BUILD_TIME__}</b><br>` +
    `zoom ${map.getZoom().toFixed(1)} · mobile ${mobile.matches} · ctxLost ${ctxLostCount}<br>` +
    `<u>datasets</u><br>${rows || '(none)'}<br>` +
    `<u>log</u><br>${diagLog.map(esc).join('<br>')}`
}
function initHud(): void {
  if (!DEBUG) return
  hudEl = document.createElement('div')
  hudEl.id = 'diag-hud'
  document.body.append(hudEl)
  renderHud()
  map.on('render', () => {
    if (map.areTilesLoaded()) renderHud()
  })
}

// ---- データセット ----
let DATASETS: DatasetDef[] = []

const sourceId = (id: string): string => `ds-${id}`
const layerId = (id: string): string => `ds-${id}-lyr`
const visibleDatasets = (): DatasetDef[] => DATASETS.filter((d) => d.on)

// canonical z順: DATASETS 配列の後ろほど地図で最前面。
// クリックマーカーは常に全データ層より前面に保つ。
function beforeIdFor(def: DatasetDef): string | undefined {
  const i = DATASETS.indexOf(def)
  for (let j = i + 1; j < DATASETS.length; j++) {
    const id = layerId(DATASETS[j].id)
    if (map.getLayer(id)) return id
  }
  return map.getLayer(MARKER_LYR) ? MARKER_LYR : undefined
}

// ---- クリック位置マーカー ----
// ラスタータイルにはクリックできる地物が無いため、ベクトル版のハイライトの代わりに
// 「どの画素を読んだか」を示す点を打つ。
const MARKER_SRC = 'click-marker'
const MARKER_LYR = 'click-marker-lyr'
const EMPTY_FC: GeoJSON.FeatureCollection = { type: 'FeatureCollection', features: [] }

function ensureMarkerLayer(): void {
  if (!map.getSource(MARKER_SRC)) {
    map.addSource(MARKER_SRC, { type: 'geojson', data: EMPTY_FC })
  }
  if (!map.getLayer(MARKER_LYR)) {
    map.addLayer({
      id: MARKER_LYR,
      type: 'circle',
      source: MARKER_SRC,
      paint: {
        'circle-radius': 6,
        'circle-color': '#175ff2',
        'circle-stroke-color': '#fff',
        'circle-stroke-width': 2.5,
      },
    })
  }
}

function setMarker(lngLat: maplibregl.LngLat | null): void {
  const src = map.getSource(MARKER_SRC) as maplibregl.GeoJSONSource | undefined
  if (!src) return
  src.setData(
    lngLat
      ? {
          type: 'FeatureCollection',
          features: [
            { type: 'Feature', geometry: { type: 'Point', coordinates: [lngLat.lng, lngLat.lat] }, properties: {} },
          ],
        }
      : EMPTY_FC,
  )
}

function ensureLayer(def: DatasetDef): void {
  if (map.getLayer(layerId(def.id))) return
  if (!map.getSource(sourceId(def.id))) {
    map.addSource(sourceId(def.id), {
      type: 'raster',
      tiles: [def.tileUrl],
      tileSize: 256,
      minzoom: def.tilejson.minzoom,
      maxzoom: def.tilejson.maxzoom,
      bounds: def.tilejson.bounds,
      attribution: def.tilejson.attribution ?? '',
    })
  }
  map.addLayer(rasterLayer(layerId(def.id), sourceId(def.id), def), beforeIdFor(def))
}

function removeLayer(def: DatasetDef): void {
  if (map.getLayer(layerId(def.id))) map.removeLayer(layerId(def.id))
  if (map.getSource(sourceId(def.id))) map.removeSource(sourceId(def.id))
}

/** 有効なデータセットのみを（正規 z順で）地図に載せる。無効なものはソースごと持たない。 */
function addDataLayers(): void {
  if (!styleReady) return
  ensureMarkerLayer()
  setMarker(point)
  for (const def of DATASETS) {
    if (def.on) ensureLayer(def)
    else removeLayer(def)
  }
}

// 背景スタイルの再読込時も、表示状態・不透明度と照会位置を復元する。
let styleReady = map.isStyleLoaded()
map.on('style.load', () => {
  styleReady = true
  addDataLayers()
})
function reloadStyle() {
  styleReady = false
  map.setStyle(getBasemapStyle(base, theme), { diff: false })
}

const closeBackground = backgroundControl()
const themeBtn = el('theme-btn')
function syncTheme() {
  const dark = theme === 'dark'
  themeBtn.setAttribute('aria-pressed', String(dark))
  document.querySelector('meta[name=theme-color]')?.setAttribute('content', dark ? '#142239' : '#ffffff')
}
syncTheme()
themeBtn.onclick = () => {
  theme = theme === 'dark' ? 'light' : 'dark'
  applyThemeAttr(theme)
  syncTheme()
  if (base === 'pale') reloadStyle()
  closeBackground()
}
const bases = document.querySelectorAll<HTMLButtonElement>('[data-base]')
for (const button of bases) {
  button.onclick = () => {
    closeBackground()
    const next = button.dataset.base as Basemap
    if (base === next) return
    base = next
    for (const b of bases) b.setAttribute('aria-pressed', String(b === button))
    reloadStyle()
  }
}

/** 指定データセット群の範囲に地図を合わせる。 */
function fitTo(defs: DatasetDef[]): void {
  if (!defs.length) return
  clearPointQuery()
  map.resize()
  const b = new maplibregl.LngLatBounds(
    [defs[0].tilejson.bounds[0], defs[0].tilejson.bounds[1]],
    [defs[0].tilejson.bounds[2], defs[0].tilejson.bounds[3]],
  )
  for (const d of defs.slice(1)) {
    b.extend([d.tilejson.bounds[0], d.tilejson.bounds[1]])
    b.extend([d.tilejson.bounds[2], d.tilejson.bounds[3]])
  }
  // duration:0 で即時に移動する。アニメーションさせると、hash:true が初期化時に書いた
  // ハッシュの hashchange が移動中に割り込み、元の位置へ戻されることがある。
  const compact = mobile.matches
  const short = map.getContainer().clientHeight < 440
  const padding = { top: short ? 52 : compact ? 78 : 92, bottom: short ? 20 : 44,
    left: compact ? 18 : 48, right: compact ? 50 : 80 }
  map.fitBounds(b, { padding, maxZoom: 15, duration: 0 })
}

// ---- 地点の照会 ----
let point: maplibregl.LngLat | null = null
let queryId = 0

function clearPointQuery() {
  queryId++
  point = null
  if (styleReady) setMarker(null)
}

panelControl(clearPointQuery)
map.on('click', async event => {
  if (mobile.matches && el('app').classList.contains('expanded') && el('app').dataset.view !== 'point') {
    showPage('layers', false)
    return
  }
  const defs = visibleDatasets()
  if (!defs.length) return
  clearPointQuery()
  const id = queryId
  point = event.lngLat.wrap()
  const { lng, lat } = point
  if (styleReady) setMarker(point)
  const content = el('point-content')
  content.textContent = '地点の値を読み込んでいます…'
  el('coordinates').textContent = `緯度 ${lat.toFixed(6)}　経度 ${lng.toFixed(6)}`
  const wasHidden = el('app').classList.contains('collapsed')
  showPage('point')
  el('point-view').querySelector('.scroll')!.scrollTop = 0
  if (mobile.matches || wasHidden) {
    map.resize()
    map.jumpTo({ center: point })
  }

  // 最前面の有効画素を採用する。通信失敗を下層の値で代用しない。
  let first = ''
  for (const def of defs.reverse()) {
    const px = await readPixel(def, lng, lat)
    if (id !== queryId) return
    const html = popupHtml(def, px)
    if (!first) first = html
    if (px === null || px.a !== 0) {
      content.innerHTML = html
      return
    }
  }
  content.innerHTML = first
})
el('copy').onclick = async () => {
  if (!point) return
  const coords = `${point.lat.toFixed(6)}, ${point.lng.toFixed(6)}`
  try {
    await navigator.clipboard.writeText(coords)
    notify('緯度と経度をコピーしました')
  } catch {
    // HTTP 接続などで Clipboard API を利用できない場合も、座標は選択できる。
    const range = document.createRange()
    range.selectNodeContents(el('coordinates'))
    window.getSelection()?.removeAllRanges()
    window.getSelection()?.addRange(range)
    notify('選択中の座標をコピーしてください')
  }
}
el('center').onclick = () => {
  if (point) map.easeTo({ center: point, duration: 250 })
}

const about = el<HTMLDialogElement>('about')
el('info').onclick = el('source').onclick = () => {
  const list = el('source-list')
  list.replaceChildren()
  for (const d of visibleDatasets()) {
    const label = document.createElement('h4')
    label.textContent = d.name
    const text = document.createElement('p')
    text.textContent = d.tilejson.attribution || '出典の記載なし'
    const url = d.tilejson.indicator?.source
    if (url && /^https?:\/\//i.test(url)) {
      const link = document.createElement('a')
      link.href = url
      link.target = '_blank'
      link.rel = 'noopener noreferrer'
      link.textContent = '配布元'
      text.append(' ', link)
    }
    list.append(label, text)
  }
  if (!list.childElementCount) list.textContent = '表示中のレイヤーはありません。'
  about.showModal()
  about.querySelector('.scroll')!.scrollTop = 0
}
el('close-about').onclick = () => about.close()
about.onclick = event => { if (event.target === about) about.close() }

// ---- 初期化 ----
function changeLayers() {
  clearPointQuery()
  addDataLayers()
  renderHud()
  map.getCanvas().classList.toggle('queryable', visibleDatasets().length > 0)
}

async function init() {
  const status = el('status')
  try {
    DATASETS = await loadDatasets(DATA_BASE, params.getAll('layer'))
    if (!DATASETS.length) throw new Error('表示できるレイヤーがありません。')
  } catch (error) {
    status.textContent = `レイヤーを読み込めませんでした。${(error as Error).message}`
    const retry = document.createElement('button')
    retry.className = 'text-action'
    retry.textContent = '再試行'
    retry.onclick = () => location.reload()
    status.append(retry)
    return
  }
  for (const d of DATASETS) if (d.archive) protocol.add(d.archive)
  layerPanel(DATASETS, {
    change: changeLayers,
    fit: fitTo,
    opacity(def, value) {
      def.opacity = value
      const id = layerId(def.id)
      if (styleReady && map.getLayer(id)) map.setPaintProperty(id, 'raster-opacity', value)
    },
  })
  status.hidden = true
  el<HTMLInputElement>('search').disabled = false
  changeLayers()
  if (!HAD_HASH) fitTo(visibleDatasets())
  diag(`datasets: ${DATASETS.map(d => d.id).join(', ')}`)
}
initHud()
void init()

// WebGL コンテキスト消失からの復帰。モバイルではメモリ逼迫時に GL コンテキストが
// 失われ、データ層がまるごと消えて戻らないことがある。復帰時に貼り直して自動回復する。
const canvas = map.getCanvas()
canvas.addEventListener(
  'webglcontextlost',
  (ev) => {
    // preventDefault しないと自動復帰イベントが発火しない
    ev.preventDefault()
    ctxLostCount++
    diag('WebGL context lost')
  },
  false,
)
canvas.addEventListener(
  'webglcontextrestored',
  () => {
    diag('WebGL context restored → relayering')
    if (map.isStyleLoaded()) addDataLayers()
    else map.once('idle', addDataLayers)
  },
  false,
)

map.on('error', (e) => {
  const msg = (e && (e as unknown as { error?: Error }).error?.message) || 'map error'
  diag(`error: ${msg}`)
})

// デバッグ/外部連携用にマップを公開
;(window as unknown as { __map: maplibregl.Map }).__map = map

// PWA: Service Worker 登録（本番のみ。dev では HMR を妨げないよう無効）
if (import.meta.env.PROD && 'serviceWorker' in navigator) {
  // 初回訪問時は「まだ SW に制御されていない」状態から activate されるため
  // controllerchange が必ず一度発火する。ここで無条件に reload すると初回に必ず
  // ページが読み直される。そのとき URL には hash:true が書いたハッシュが付いているので、
  // 「URL で位置が指定されていない初回」の判定が壊れ、データ範囲への自動フィットが効かない。
  // 既に制御されていた場合（＝本当の SW 更新）だけ読み直す。
  const hadController = !!navigator.serviceWorker.controller
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('sw.js').catch(() => {})
  })
  let refreshing = false
  navigator.serviceWorker.addEventListener('controllerchange', () => {
    if (!hadController || refreshing) return
    refreshing = true
    window.location.reload()
  })
}
