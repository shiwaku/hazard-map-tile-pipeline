// ビルドしたビューワと手元の固定版を、専用のヘッドレスChromiumで検査する。
// ローカルファイルはブラウザの中だけで配信する。外部の背景地図は明示指定時だけ読み込む。
import { strict as assert } from 'node:assert'
import { createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { basename, resolve, sep } from 'node:path'
import { chromium } from 'playwright-core'

const readJson = async file => JSON.parse(await readFile(file, 'utf8'))
const config = await readJson('../config/pages-tiles.json')
const specs = await readJson('../config/pages-layers.json')
const folder = resolve(process.argv.slice(2).find(arg => arg !== '--basemap') ?? `../output/${config.tag}`)
const site = 'http://127.0.0.1/hazardmap-tile-pipeline/'
const withBase = process.argv.includes('--basemap')
const bytes = new Map()
for (const [name, sha] of Object.entries({ 'datasets.json': config.datasets_sha256,
    ...Object.fromEntries(Object.entries(config.layers).map(([id, hash]) => [id + '.pmtiles', hash])) })) {
  const data = await readFile(resolve(folder, name))
  assert.equal(createHash('sha256').update(data).digest('hex'), sha, name)
  bytes.set(name, data)
}
const layers = JSON.parse(bytes.get('datasets.json')).datasets
const ids = layers.map(d => d.id)
assert.deepEqual(ids, Object.keys(config.layers))
const errors = []
let rangeCount = 0
let baseCount = 0
const browser = await chromium.launch({
  headless: true,
  executablePath: process.env.CHROMIUM_PATH,
  args: ['--disable-background-networking', '--use-angle=swiftshader'],
})
const screenshots = withBase ? 'test-results' : 'test-results/offline'
await mkdir(screenshots, { recursive: true })

async function respond(route) {
  const req = route.request()
  const url = new URL(req.url())
  if (!url.href.startsWith(site)) {
    if (withBase && url.protocol === 'https:' && ['cyberjapandata.gsi.go.jp', 'gsi-cyberjapan.github.io'].includes(url.hostname)) {
      return route.continue()
    }
    return route.abort()
  }
  const name = url.pathname.slice(new URL(site).pathname.length) || 'index.html'
  if (name === 'datasets.json') return route.fulfill({ contentType: 'application/json', body: bytes.get(name) })
  if (bytes.has(name)) {
    const bin = bytes.get(name)
    const match = /^bytes=(\d+)-(\d+)$/.exec(req.headers().range ?? '')
    assert(match, '部分取得が必要です')
    const start = Number(match[1]), end = Math.min(Number(match[2]), bin.length - 1)
    assert(start <= end)
    rangeCount++
    return route.fulfill({ status: 206, body: bin.subarray(start, end + 1), headers: {
      'Content-Range': `bytes ${start}-${end}/${bin.length}`, 'Accept-Ranges': 'bytes',
    } })
  }
  const file = resolve('dist', name)
  if (!file.startsWith(resolve('dist') + sep)) return route.abort()
  return route.fulfill({ path: file })
}

async function openMap(width, height, id) {
  const mobile = width <= 760
  const page = await browser.newPage({
    viewport: { width, height }, isMobile: mobile, hasTouch: mobile,
    locale: 'ja-JP', reducedMotion: 'reduce', colorScheme: 'light', serviceWorkers: 'block',
  })
  page.setDefaultTimeout(15000)
  page.on('pageerror', e => { errors.push(e.message); console.error(e.message) })
  page.on('response', res => {
    if (res.url().startsWith(site) && res.status() >= 400) errors.push(basename(res.url()))
    if (res.url().startsWith('https://cyberjapandata.gsi.go.jp/') && res.ok()) baseCount++
  })
  await page.route('**/*', respond)
  await page.goto(site + (id ? '?layer=' + id : ''))
  await page.waitForFunction(n => document.querySelectorAll('#layers input').length === n, ids.length)
  await activeLayer(page, id || ids[0])
  return page
}
async function activeLayer(page, id) {
  await page.waitForFunction(key => window.__map?.getLayer('ds-' + key + '-lyr') &&
    document.querySelector('#number').textContent === '1', id)
}
async function snapshot(page, name) {
  await page.evaluate(() => document.fonts.ready.then(() => true))
  // networkidle は同じページ内で地域を移動した直後の描画を保証しない。
  await page.waitForFunction(includeBase => {
    const map = window.__map
    if (map.isMoving()) return false
    const sources = Object.keys(map.getStyle().sources).filter(name => name.startsWith('ds-'))
    if (includeBase && map.getSource('v')) sources.push('v')
    return sources.length && sources.every(name => map.isSourceLoaded(name))
  }, withBase, { timeout: 8000 }).catch(async error => {
    const state = await page.evaluate(() => {
      const map = window.__map
      return { moving: map.isMoving(), loaded: map.loaded(), tiles: map.areTilesLoaded(),
        sources: Object.keys(map.getStyle().sources).map(k => [k, map.isSourceLoaded(k)]),
        size: [map.getCanvas().width, map.getCanvas().height] }
    })
    console.error({ name, state: JSON.stringify(state), rangeCount })
    throw error
  })
  await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))))
  const overflow = await page.evaluate(() => [...document.querySelectorAll(
    'body,#panel,.page,.scroll,.layer-row,#stage,#bar,.actions,.mobile-row,.subhead,#legend-content,#point-content'
  )].filter(el => el.clientWidth && el.scrollWidth > el.clientWidth + 2).map(el => el.id || el.className))
  assert.deepEqual(overflow, [], name)
  await page.screenshot({ path: screenshots + '/' + name + '.png', animations: 'disabled' })
}
async function find(page, text, id) {
  const search = page.locator('#search')
  await search.fill(text)
  await search.press('ArrowDown')
  await search.press('Enter')
  await activeLayer(page, id)
  assert.equal(await page.locator('#suggestions').isVisible(), false)
}
async function query(page, id, example, point = specs[id].points[0], zoom = 15) {
  // 既知の画素を画面の中央に置き、実際のポインター操作で最大ズームの値を取得する。
  await page.evaluate(([p, z]) => { window.__map.jumpTo({ center: p, zoom: z }) }, [point, zoom])
  const box = await page.locator('#map canvas').boundingBox()
  const x = box.x + box.width / 2, y = box.y + box.height / 2
  if (page.viewportSize().width <= 760) await page.touchscreen.tap(x, y)
  else await page.mouse.click(x, y)
  await page.waitForSelector('#point-content .pp-title')
  const text = await page.locator('#point-content').textContent()
  assert(!/取得できません|無効値|凡例に無い/.test(text), text)
  if (example) assert(text.includes(example), text)
  assert(text.includes('ZL' + layers.find(d => d.id === id).metadata.maxzoom), text)
  const title = await page.locator('#point-content b').first().textContent()
  const rgba = text.match(/RGBA\((\d+), (\d+), (\d+), (\d+)\)/)
  assert(rgba && rgba[4] === '255', text)
  return { point, title, rgba: rgba.slice(1).map(Number) }
}
async function desktop() {
  const page = await openMap(1440, 900)
  const click = selector => page.locator(selector).first().click()
  await snapshot(page, 'desktop')
  assert.equal(await page.locator('#mode').isVisible(), true)
  const center = await page.evaluate(() => window.__map.getCenter().toArray())
  await click('#swap')
  await activeLayer(page, 'ishikawa-saigawa-palette')
  assert.deepEqual(await page.evaluate(() => window.__map.getCenter().toArray()), center)
  assert.deepEqual(new URL(page.url()).searchParams.getAll('layer'), ['ishikawa-saigawa-palette'])
  await snapshot(page, 'saigawa')
  await click('#swap')
  await activeLayer(page, ids[0])
  await click('#collapse')
  assert.equal(await page.locator('#panel').isVisible(), false)
  await click('#restore')
  await click('#all-on')
  assert.equal(await page.locator('#number').textContent(), String(ids.length))
  assert.deepEqual(new URL(page.url()).searchParams.getAll('layer'), ids)
  await page.reload()
  await page.waitForFunction(n => document.querySelectorAll('#layers input:checked').length === n, ids.length)
  await click('#all-off')
  assert.equal(await page.locator('#empty').isVisible(), true)
  await click('#empty-reset')
  assert.equal(await page.locator('#number').textContent(), '1')
  const uji = page.locator('.area').filter({ hasText: '宇治川' })
  await uji.locator('.text-action').click()
  assert.equal(await page.locator('#number').textContent(), '2')
  assert.equal(await uji.locator('input:checked').count(), 1)
  await click('#reset')
  await activeLayer(page, ids[0])
  await page.keyboard.press('/')
  assert.equal(await page.locator('#search').evaluate(e => e === document.activeElement), true)
  await page.locator('#search').fill('名古屋')
  const search = page.locator('#search')
  await search.dispatchEvent('keydown', { key: 'Enter', isComposing: true })
  assert.equal(await page.locator('#hits > *').count(), 4)
  assert.equal(await search.getAttribute('aria-expanded'), 'true')
  await search.fill('存在しないレイヤー')
  assert.equal(await page.locator('#hits > *').count(), 0)
  await page.keyboard.press('Escape')
  await find(page, '名古屋市　浸水深 区分', 'nagoya-depth-palette')
  await snapshot(page, 'nagoya')
  await click('#show-legend')
  assert.equal(await page.locator('.lg-row').count(), 7)
  await page.locator('#opacity').press('ArrowLeft')
  assert.equal(await page.locator('#opacity-value').textContent(), '70%')
  assert.equal(await page.evaluate(() =>
    window.__map.getPaintProperty('ds-nagoya-depth-palette-lyr', 'raster-opacity')), 0.7)
  await snapshot(page, 'legend')
  await click('#go-layer')
  await query(page, 'nagoya-depth-palette', '1 m以上3 m未満')
  await snapshot(page, 'point')
  await click('#point-view .back')
  await find(page, '犀川 数値', 'ishikawa-saigawa-numeric')
  await query(page, 'ishikawa-saigawa-numeric', '0.82 m')
  await click('#point-view .dismiss')
  if (!withBase) {
    // 背景地図の通信を増やさず、設定に登録した全地点を最大ズームより拡大して調べる。
    const readings = {}
    for (const id of ids) {
      await find(page, id, id)
      readings[id] = []
      for (const point of specs[id].points) {
        readings[id].push(await query(page, id, null, point, 21))
        await click('#point-view .back')
      }
    }
    await writeFile('test-results/values.json', JSON.stringify(readings, null, 2))
    await find(page, ids[0], ids[0])
  }
  await click('#bases-btn')
  await click('#theme-btn')
  await activeLayer(page, ids[0])
  assert.equal(await page.locator('html').getAttribute('data-theme'), 'dark')
  await click('#fit')
  await snapshot(page, 'dark')
  await click('#bases-btn')
  await click('[data-base=photo]')
  await activeLayer(page, ids[0])
  await page.waitForFunction(() => !!window.__map.getSource('photo'))
  await click('#info')
  const license = await readFile('LICENSE', 'utf8')
  assert.match(license, /^MIT License/)
  assert.equal((await page.locator('#license').textContent()).trim().replaceAll('\r', ''), license.trim().replaceAll('\r', ''))
  assert.match(await page.locator('#source-list').textContent(), /犀川/)
  const notices = await page.evaluate(async () => {
    const url = document.querySelector('#about a[href$="third-party-notices.txt"]').href
    return (await fetch(url)).text()
  })
  assert.match(notices, /maplibre-gl/)
  assert.match(notices, /pmtiles/i)
  await page.keyboard.press('Escape')
  await page.close()
}

async function mobile() {
  const page = await openMap(390, 844, 'ksj-flood-ujigawa')
  await snapshot(page, 'mobile')
  await page.tap('#mobile-layers')
  await snapshot(page, 'mobile-layers')
  await page.tap('#show-map')
  await page.tap('#mobile-legend')
  assert.equal(await page.locator('.lg-row').count(), 6)
  await page.tap('#legend-view .dismiss')
  await query(page, 'ksj-flood-ujigawa', '0.5〜3.0m未満')
  await snapshot(page, 'mobile-point')
  await page.tap('#point-view .dismiss')
  await find(page, '名古屋 継続 数値', 'nagoya-duration-numeric')
  await query(page, 'nagoya-duration-numeric', '1472.20 min（単位は推定）')
  await page.tap('#point-view .dismiss')
  await page.setViewportSize({ width: 320, height: 568 })
  await page.tap('#mobile-layers')
  await snapshot(page, 'small-layers')
  await page.tap('#show-map')
  await snapshot(page, 'small')
  // モバイルから横向きのレイアウトへ移っても、選択と地図が維持される。
  await page.setViewportSize({ width: 844, height: 390 })
  await activeLayer(page, 'nagoya-duration-numeric')
  await snapshot(page, 'landscape')
  await page.close()
}

try {
  await desktop()
  await mobile()
  assert.equal(errors.length, 0, errors.join('\n'))
  assert(rangeCount > 0)
  if (withBase) assert(baseCount > 0, '背景タイルの応答がありません')
  console.log('ブラウザ検査に合格', { layers: ids.length, rangeCount, baseCount })
} finally {
  await browser.close()
}
