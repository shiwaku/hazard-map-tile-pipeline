import assert from 'node:assert/strict'
import test from 'node:test'
import { describe, formatNumeric, loadDatasets, popupHtml, readPixel } from '../viewer/src/layers.ts'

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

test('地点照会は最大ズームのタイルを取得する', async () => {
  const previous = globalThis.Image
  let url
  globalThis.Image = class {
    set src(value) {
      url = value
      this.onerror()
    }
  }
  try {
    const result = await readPixel(data, 136.85, 35.18)
    assert.match(url, /^\/xyz\/18\//)
    assert.equal(result.z, 18)
    assert.equal(result.missing, true)
  } finally {
    globalThis.Image = previous
  }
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
