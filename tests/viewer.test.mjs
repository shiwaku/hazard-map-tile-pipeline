import assert from 'node:assert/strict'
import test from 'node:test'
import { describe, formatNumeric, popupHtml, readPixel } from '../viewer/src/layers.ts'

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
