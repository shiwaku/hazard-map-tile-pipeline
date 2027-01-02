import assert from 'node:assert/strict'
import test from 'node:test'
import { layerGroups, layerLabel, pairedLayer, searchLayers } from '../viewer/src/catalog.ts'
import { describe, forcingMarkup, formatNumeric, indicatorMarkup, loadDatasets, popupHtml, readPixel } from '../viewer/src/layers.ts'

const data = {
  id: 'test',
  name: 'test',
  tileUrl: '/xyz/{z}/{x}/{y}.png',
  tilejson: {
    minzoom: 9,
    maxzoom: 18,
    datapng: {
      value_kind: 'depth',
      tile_type: 'numeric',
      value_field: 'measure',
      numeric: { factor: 0.0001, offset: 0, unit: 'm' },
    },
  },
}
const hit = { z: 18, x: 1, y: 2, i: 3, j: 4, r: 0, g: 0, b: 1, a: 255 }

test('前提降雨はレイヤー別の公表値だけを表示し、未設定なら従来の凡例を保つ', () => {
  assert.equal(forcingMarkup(data), '')
  const river = structuredClone(data)
  const forcing = river.tilejson.forcing = {
    scenario: '想定最大規模', region: '⑬四国南部', area_km2: null, duration_hr: 24,
    rainfall_mm: 1176, rainfall_1h_mm: 163, source: 'https://example.test/map.pdf',
  }
  const html = forcingMarkup(river)
  assert.match(html, /24時間 1176 mm・1時間 163 mm/)
  assert.match(html, /⑬四国南部・面積の記載なし/)
  assert.match(html, /href="https:\/\/example.test\/map.pdf"/)
  forcing.area_km2 = 12.5
  forcing.scenario = '<img>'
  forcing.source = 'javascript:alert(1)'
  const escaped = forcingMarkup(river)
  assert.match(escaped, /12.5 km²/)
  assert.doesNotMatch(escaped, /<img>|javascript:/)
})

test('係数とオフセットの小数桁を残し、透明画素とゼロを区別する', () => {
  assert.match(popupHtml(data, hit), /0\.0001 m/)
  assert.match(popupHtml(data, { ...hit, b: 0 }), /0\.0000 m/)
  assert.match(popupHtml(data, { ...hit, a: 0 }), /無効値/)
  assert.equal(formatNumeric(1e-7, { factor: 1e-7, offset: 0 }), '0.0000001')
  assert.equal(formatNumeric(0.001, { factor: 0.01, offset: 0.001 }), '0.001')
  assert.equal(formatNumeric(1, { factor: 0.01, offset: 0 }), '1.00')
})

test('実数値の属性を浸水深に固定しない', () => {
  const duration = structuredClone(data)
  duration.tilejson.datapng.numeric = { factor: 0.01, offset: 0, unit: 'min' }
  assert.doesNotMatch(describe(duration), /浸水深/)
  assert.match(popupHtml(duration, hit), /0\.01 min/)
})

test('時間区分を時刻と混同せず、量・単位の確度・区分をレイヤー別に表示する', () => {
  const d = structuredClone(data)
  d.tilejson.indicator = {
    name: '浸水開始時間', hazard: '津波', representation: 'rank', unit: 'min',
    time_reference: '地震発生から浸水深が30 cmに達するまで',
    source: 'https://example.test/start',
  }
  d.tilejson.datapng = { tile_type: 'palette', value_kind: 'rank', value_field: '浸水時間' }
  d.legend = { items: [{ r: 0, g: 0, b: 1, rank: 10, title: '0〜10分' }] }
  assert.match(indicatorMarkup(d), /津波・浸水開始時間（min）/)
  const html = popupHtml(d, hit)
  assert.match(html, /0〜10分/)
  assert.match(html, /指標<\/dt><dd>浸水開始時間（min）/)
  assert.match(html, /元コード<\/dt><dd>10/)
  assert.match(html, /地震発生から浸水深が30 cm/)
  assert.doesNotMatch(popupHtml(d, { ...hit, a: 0 }), /浸水なし/)
  d.tilejson.indicator.representation = 'category'
  assert.match(describe(d), /区分コード/)
  d.tilejson.indicator = { name: '時間', hazard: '洪水', representation: 'quantity', unit: 'min',
    unit_status: 'inferred', source: 'javascript:alert(1)' }
  d.tilejson.datapng = { tile_type: 'numeric', value_kind: 'depth', value_field: 't',
    numeric: { factor: 0.01, offset: 0, unit: 'min' } }
  assert.match(indicatorMarkup(d), /min・推定/)
  assert.doesNotMatch(indicatorMarkup(d), /javascript:/)
  assert.match(popupHtml(d, hit), /0\.01 min（単位は推定）/)
  d.tilejson.indicator = { name: '浸水継続時間', hazard: '洪水', representation: 'quantity', unit: 'h' }
  d.tilejson.datapng.numeric = { factor: 1, offset: 0, unit: 'h' }
  assert.match(popupHtml(d, hit), /<b>1 h<\/b>.*浸水継続時間/)
  assert.doesNotMatch(popupHtml(d, hit), /浸水深/)
  d.tilejson.indicator = { name: '想定震度', hazard: '地震', representation: 'quantity' }
  d.tilejson.datapng.numeric = { factor: .001, offset: 0, unit: '' }
  assert.match(popupHtml(d, hit), /<b>0\.001<\/b>.*想定震度/)
})

test('標準メッシュの浸水開始時間は凡例と地点照会で同じ起点を示す', () => {
  const d = structuredClone(data)
  d.tilejson.indicator = {
    hazard: '津波', name: '浸水開始時間', representation: 'quantity', unit: '分',
    time_reference: '水面変動発生から', unit_status: 'documented',
  }
  d.tilejson.datapng = { tile_type: 'palette', value_kind: 'depth', value_field: '浸水開始時間' }
  d.legend = { indicator: d.tilejson.indicator, items: [
    { r: 0, g: 0, b: 1, rank: 1, title: '10分未満' },
    { r: 0, g: 0, b: 2, rank: 2, title: '10分以上' },
  ] }
  for (const html of [indicatorMarkup(d), popupHtml(d, hit)]) {
    assert.match(html, /浸水開始時間（分）/)
    assert.match(html, /水面変動発生から/)
    assert.doesNotMatch(html, /浸水継続時間|発災から/)
  }
  assert.match(popupHtml(d, hit), /10分未満/)
  assert.match(popupHtml(d, { ...hit, b: 2 }), /10分以上/)
})

test('XYZの照会では最大ズームを取得し、404だけを未収録とする', async t => {
  const request = t.mock.method(globalThis, 'fetch', async () => new Response(null, { status: 404 }))
  const result = await readPixel(data, 136.85, 35.18)
  assert.match(request.mock.calls[0].arguments[0], /^\/xyz\/18\//)
  assert.equal(result.z, 18)
  assert.equal(result.missing, true)
  assert.match(popupHtml(data, result), /値なし・範囲外/)

  t.mock.method(console, 'warn', () => {})
  request.mock.mockImplementation(async () => new Response(null, { status: 503 }))
  assert.equal(await readPixel(data, 136.85, 35.18), null)
  request.mock.mockImplementation(async () => { throw new Error('offline') })
  const failed = await readPixel(data, 136.85, 35.18)
  assert.match(popupHtml(data, failed), /取得できません/)
  assert.doesNotMatch(popupHtml(data, failed), /値なし|浸水なし/)
})

test('URLで指定したレイヤーだけを開き、未指定・未知のIDは先頭を開く', async (t) => {
  const base = 'https://example.test/map'
  const datasets = ['first', 'nagoya-depth-palette'].map((id) => ({
    id, tilejson: `${id}/tiles/tiles.json`,
  }))
  const location = globalThis.location
  globalThis.location = { href: base + '/' }
  t.after(() => {
    if (location === undefined) delete globalThis.location
    else globalThis.location = location
  })
  t.mock.method(globalThis, 'fetch', async (url) =>
    Response.json(url.endsWith('/datasets.json') ? { datasets } : { tiles: ['./{z}/{x}/{y}.png'] }),
  )
  for (const id of [undefined, 'unknown', 'nagoya-depth-palette']) {
    const defs = await loadDatasets(base, id)
    const active = defs.filter((d) => d.on).map((d) => d.id)
    assert.deepEqual(active, [id === 'nagoya-depth-palette' ? id : 'first'])
  }
})

test('複数のlayer指定で表示順を変えず、重複・未知のIDを除く', async t => {
  const saved = globalThis.location
  globalThis.location = { href: 'https://example.test/map/' }
  t.after(() => {
    if (saved === undefined) delete globalThis.location
    else globalThis.location = saved
  })
  const datasets = ['a', 'b', 'c'].map(id => ({ id, pmtiles: id + '.pmtiles', metadata: { name: id } }))
  t.mock.method(globalThis, 'fetch', async () => Response.json({ datasets }))
  for (const [keys, expected] of [[['c', 'none', 'a', 'c'], ['a', 'c']], [['none'], ['a']], [[], ['a']]]) {
    const layers = await loadDatasets('.', keys)
    assert.deepEqual(layers.filter(d => d.on).map(d => d.id), expected)
  }
})

test('地域・指標・単位の抽出では、推定表記とケース名を保持し、同じ単位を重ねない', () => {
  const river = structuredClone(data)
  river.name = '名古屋市 浸水継続時間（分・推定）'
  river.tilejson.indicator = { name: '浸水継続時間', hazard: '洪水', unit_status: 'inferred' }
  river.tilejson.datapng.numeric.unit = 'min'
  assert.deepEqual(layerLabel(river), {
    area: '名古屋市', title: '浸水継続時間', format: '数値（分・推定）', numeric: true,
  })
  river.name = '名古屋市 浸水継続時間（ケース１）'
  assert.equal(layerLabel(river).title, '浸水継続時間（ケース１）')
  const group = layerGroups([river, data])
  assert.deepEqual([...group.keys()], ['名古屋市', ''])
  assert.equal(layerLabel(data).title, data.name)
})

test('レイヤーの絞り込みは全角半角・大文字小文字と複数語に対応する', () => {
  const def = { ...data, id: 'river-a', name: '石川県 犀川 浸水深（m）' }
  const items = [def, data]
  assert.deepEqual(searchLayers(items, ' 犀川　数値 '), [def])
  assert.deepEqual(searchLayers(items, 'ＲＩＶＥＲ-Ａ'), [def])
  assert.deepEqual(searchLayers(items, '犀川 区分'), [])
  assert.deepEqual(searchLayers(items, '  '), items)
})

test('区分と数値は同じ指標・想定条件・範囲のペアだけを切り替える', () => {
  const n = structuredClone(data)
  n.id = 'river-numeric'
  n.tilejson.indicator = { name: '浸水深', hazard: '洪水', unit: 'm', scenario: '計画規模' }
  n.tilejson.bounds = [136, 35, 137, 36]
  const p = structuredClone(n)
  p.id = 'river-palette'
  p.tilejson.datapng.tile_type = 'palette'
  assert.equal(pairedLayer(n, [n, p]), p)
  assert.equal(pairedLayer(p, [n, p]), n)
  for (const change of [{ name: '継続時間' }, { hazard: '津波' }, { unit: '分' },
    { scenario: '想定最大規模' }, { time_reference: '発災から' }, { source: 'https://example.test' }]) {
    const other = structuredClone(p)
    Object.assign(other.tilejson.indicator, change)
    assert.equal(pairedLayer(n, [n, other]), undefined)
  }
  p.tilejson.bounds[2] += .1
  assert.equal(pairedLayer(n, [n, p]), undefined)
  assert.equal(pairedLayer(data, [data]), undefined)
})

test('PMTilesでは最大ズームのWebPを読み、未収録と通信失敗を区別する', async (t) => {
  const calls = []
  const archive = {
    async getZxy(...args) {
      calls.push(args)
      return undefined
    },
  }
  const def = { ...data, archive }
  const missing = await readPixel(def, 136.88, 35.12)
  assert.equal(missing.missing, true)
  assert.deepEqual(calls, [[18, missing.x, missing.y]])
  t.mock.method(console, 'warn', () => {})
  archive.getZxy = async () => { throw new Error('Range request failed') }
  assert.equal(await readPixel(def, 136.88, 35.12), null)

  archive.getZxy = async () => ({ data: new ArrayBuffer(4) })
  const bitmap = { close: t.mock.fn() }
  const previous = { document: globalThis.document, createImageBitmap: globalThis.createImageBitmap }
  t.after(() => {
    for (const [key, value] of Object.entries(previous)) {
      if (value === undefined) delete globalThis[key]
      else globalThis[key] = value
    }
  })
  globalThis.createImageBitmap = t.mock.fn(async () => bitmap)
  const ctx = {
    drawImage: t.mock.fn(),
    getImageData: () => ({ data: [0, 40, 230, 255] }),
  }
  globalThis.document = { createElement: () => ({ getContext: () => ctx }) }
  const result = await readPixel(def, 136.88, 35.12)
  const [blob, options] = globalThis.createImageBitmap.mock.calls[0].arguments
  assert.equal(blob.type, 'image/webp')
  assert.equal(options.colorSpaceConversion, 'none')
  assert.deepEqual(ctx.drawImage.mock.calls[0].arguments, [bitmap, missing.i, missing.j, 1, 1, 0, 0, 1, 1])
  assert.equal(bitmap.close.mock.callCount(), 1)
  assert.match(popupHtml(def, result), /1\.0470 m/)
})
