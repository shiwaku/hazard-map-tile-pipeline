import { layerGroups, layerLabel, pairedLayer } from './catalog'
import { el, searchControl } from './controls'
import { icon } from './icons'
import {
  type DatasetDef, describe, esc, forcingMarkup, formatNumeric, indicatorMarkup, legendFor, opacityOf,
} from './layers'

const mobile = window.matchMedia('(max-width: 760px)')
type Page = 'layers' | 'legend' | 'point'
const app = el('app')

/** 地図の表示領域は CSS で決定する。表示後に合わせる場合は map.resize() を先に呼ぶ。 */
export function showPage(view: Page, open = true) {
  app.dataset.view = view
  for (const page of ['layers', 'legend', 'point']) el(page + '-view').hidden = view !== page
  app.classList.toggle('expanded', open && mobile.matches)
  app.classList.toggle('collapsed', !open && !mobile.matches)
  el('handle').setAttribute('aria-expanded', String(open))
  el('handle').setAttribute('aria-label', open ? 'パネルを閉じる' : 'パネルを開く')
}

export function panelControl(clear: () => void) {
  function open(show: boolean) {
    clear()
    showPage('layers', show)
  }
  el('collapse').onclick = () => { open(false); el('restore').focus() }
  el('restore').onclick = () => { open(true); el('collapse').focus() }
  el('mobile-layers').onclick = () => open(true)
  el('show-map').onclick = el('mobile-close').onclick = () => open(false)
  document.querySelectorAll<HTMLButtonElement>('.back').forEach(button => {
    button.onclick = () => open(true)
  })
  document.querySelectorAll<HTMLButtonElement>('.dismiss').forEach(button => {
    button.onclick = () => open(!mobile.matches)
  })
  mobile.addEventListener('change', () => open(!mobile.matches))
  document.addEventListener('keydown', e => {
    if (e.key !== 'Escape' || e.defaultPrevented || el<HTMLDialogElement>('about').open || !el('bases').hidden) return
    if (app.dataset.view !== 'layers' || app.classList.contains('expanded')) open(!mobile.matches)
  })
  const handle = el('handle')
  let origin: number | undefined
  let dragged = false
  handle.onpointerdown = event => {
    origin = event.clientY
    dragged = false
    handle.setPointerCapture(event.pointerId)
  }
  handle.onpointerup = event => {
    if (origin !== undefined && Math.abs(event.clientY - origin) > 20) {
      dragged = true
      open(event.clientY < origin)
    }
    origin = undefined
  }
  handle.onpointercancel = () => { origin = undefined }
  handle.onclick = event => {
    if (!dragged || event.detail === 0) open(!app.classList.contains('expanded'))
    dragged = false
  }
  // 検索候補と背景の選択肢が開いたシートの下に隠れないようにする。
  const closeOnMobile = () => {
    if (mobile.matches && app.classList.contains('expanded')) open(false)
  }
  el('search').addEventListener('focus', closeOnMobile)
  el('bases-btn').addEventListener('click', closeOnMobile)
  open(!mobile.matches)
}

function legendMarkup(def: DatasetDef) {
  const dp = def.tilejson.datapng
  if (dp?.tile_type === 'numeric' && dp.numeric) {
    const n = dp.numeric
    const range = n.value_min !== undefined && n.value_max !== undefined
      ? `${formatNumeric(n.value_min, n)} 〜 ${formatNumeric(n.value_max, n)} ${n.unit}`
      : n.unit || '単位なし'
    return `<h3>数値の読み方</h3><div class="numeric-range">${esc(range)}</div>
      <p>地図の色は数値を記録するためのものです。地図上の地点を選ぶと値を確認できます。</p>
      <details><summary>RGBの復号式</summary><code>v = ${esc(String(n.factor))} × (2¹⁶r′ + 2⁸g + b) + ${esc(String(n.offset))}</code></details>`
  }
  const items = legendFor(def)
  if (!items.length) return '<p>凡例情報がありません。</p>'
  const rows = items.map(it => `<div class="lg-row"><i style="background:${it.color}"></i>${esc(it.label)}</div>`)
  return '<h3>区分と色</h3>' + rows.join('')
}

interface MapActions {
  change(): void
  fit(defs: DatasetDef[]): void
  opacity(def: DatasetDef, value: number): void
}

export function layerPanel(defs: DatasetDef[], map: MapActions) {
  const initial = defs.find(d => d.on) ?? defs[0]
  const inputs = new Map<DatasetDef, HTMLInputElement>()
  const select = el<HTMLSelectElement>('legend-select')
  const toggle = el<HTMLInputElement>('legend-on')
  const opacity = el<HTMLInputElement>('opacity')
  let current = initial
  const visible = () => defs.filter(d => d.on)

  function sync() {
    const active = visible()
    for (const [def, input] of inputs) input.checked = def.on
    el('mobile-number').textContent = el('number').textContent = String(active.length)
    el('baseline').textContent = `/ 全${defs.length}層`
    el('mobile-current').textContent = active.at(-1)?.name ?? 'レイヤーを選んでください'
    el('empty').hidden = active.length !== 0
    el<HTMLButtonElement>('all-on').disabled = active.length === defs.length
    el<HTMLButtonElement>('all-off').disabled = !active.length
    el<HTMLButtonElement>('fit').disabled = !active.length
    toggle.checked = current.on

    const only = active.length === 1 ? active[0] : undefined
    const paired = only && pairedLayer(only, defs)
    const numeric = active.some(d => layerLabel(d).numeric)
    el('mode').hidden = !numeric && !paired
    el('mode-label').textContent = numeric ? '数値の色は危険度を示しません' : '区分を表示中'
    el('swap').hidden = !paired
    el('swap').textContent = numeric ? '区分で見る' : '数値で見る'
    el('swap').onclick = () => {
      if (!only || !paired) return
      only.on = false
      paired.on = true
      apply()
      if (app.dataset.view === 'legend') openLegend(paired)
    }
  }

  function apply() {
    const active = visible()
    const url = new URL(location.href)
    url.searchParams.delete('layer')
    for (const def of active) url.searchParams.append('layer', def.id)
    history.replaceState(history.state, '', url)
    map.change()
    sync()
  }

  function move(targets: DatasetDef[]) {
    showPage('layers', !mobile.matches)
    map.fit(targets)
  }

  function focusOnly(def: DatasetDef) {
    for (const d of defs) d.on = d === def
    apply()
    move([def])
  }

  function openLegend(def = visible().at(-1) ?? initial) {
    current = def
    select.value = def.id
    toggle.checked = def.on
    opacity.value = String(opacityOf(def))
    el('opacity-value').textContent = `${Math.round(opacityOf(def) * 100)}%`
    el('legend-content').innerHTML = legendMarkup(def) + indicatorMarkup(def) + forcingMarkup(def) +
      `<details><summary>データの説明</summary><p>${esc(describe(def))}</p></details>`
    showPage('legend')
    el('legend-view').querySelector('.scroll')!.scrollTop = 0
  }

  function layerRow(def: DatasetDef) {
    const { title, format, numeric } = layerLabel(def)
    const row = document.createElement('div')
    row.className = 'layer-row'
    const name = def.tilejson.indicator?.name ?? title
    const symbol = /時間|時刻/.test(name) ? 'clock' : /浸水|水深|洪水/.test(name) ? 'waves' : 'layers'
    const label = document.createElement('label')
    label.innerHTML = icon(symbol, 18) + `<span class="layer-title">${esc(title)}</span>
      <span class="format ${numeric ? 'numeric' : 'palette'}">${esc(format)}</span>`
    const input = document.createElement('input')
    input.type = 'checkbox'
    input.setAttribute('aria-label', def.name)
    input.onchange = () => {
      def.on = input.checked
      apply()
    }
    inputs.set(def, input)
    label.append(input)
    const info = document.createElement('button')
    info.className = 'row-info'
    info.title = `${def.name}の凡例・設定`
    info.setAttribute('aria-label', info.title)
    info.innerHTML = icon('info', 16)
    info.onclick = () => openLegend(def)
    row.append(label, info)
    return row
  }

  for (const [area, group] of layerGroups(defs)) {
    const section = document.createElement('section')
    section.className = 'area'
    const heading = document.createElement('div')
    heading.className = 'section-head'
    const title = document.createElement('h3')
    title.innerHTML = icon('pin', 16) + esc(area || 'その他のデータ')
    const fit = document.createElement('button')
    fit.className = 'text-action'
    fit.innerHTML = icon('expand', 14) + 'この範囲へ'
    fit.setAttribute('aria-label', `${area || 'その他のデータ'}の範囲へ`)
    fit.onclick = () => {
      if (!group.some(d => d.on)) {
        const first = group.find(d => !layerLabel(d).numeric) ?? group[0]
        first.on = true
        apply()
      }
      move(group.filter(d => d.on))
    }
    heading.append(title, fit)
    section.append(heading, ...group.map(layerRow))
    el('layers').append(section)
  }

  select.replaceChildren(...defs.map(d => new Option(d.name, d.id)))
  select.onchange = () => openLegend(defs[select.selectedIndex])
  toggle.onchange = () => { current.on = toggle.checked; apply() }
  opacity.oninput = () => {
    const value = Number(opacity.value)
    el('opacity-value').textContent = `${Math.round(value * 100)}%`
    map.opacity(current, value)
  }
  el('show-legend').onclick = el('mobile-legend').onclick = () => openLegend()
  el('go-layer').onclick = () => { current.on = true; apply(); move([current]) }
  el('reset').onclick = el('empty-reset').onclick = () => {
    for (const d of defs) {
      delete d.opacity
      map.opacity(d, opacityOf(d))
    }
    focusOnly(initial)
  }
  for (const flag of [true, false]) {
    el(flag ? 'all-on' : 'all-off').onclick = () => {
      for (const d of defs) d.on = flag
      apply()
    }
  }
  searchControl(defs, focusOnly)
  sync()
}
