import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'
const origin = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5197'
assert.ok(['localhost','127.0.0.1'].includes(new URL(origin).hostname))
assert.ok(!['8090','8765'].includes(new URL(origin).port))
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox'] })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  await page.goto(`${origin}/?python=1`)
  await page.waitForFunction(() => !!window.__webvspIsolated)
  const evidence = await page.evaluate(async () => {
    const api = window.__webvspIsolated
    const blank = await api.captureBlankDesignBase()
    const candidate = await api.buildIsolatedDesign({ bytes: blank.bytes, name: '' }, [
      { kind: 'add_geometry', ref: 'wing', type: 'WING', name: 'View wing' },
      { kind: 'add_control_surface', target: { ref: 'wing' }, name: 'Elevon', surface_index: 0, u_start: .2, u_end: .8, chord_fraction: .25 },
      { kind: 'add_geometry', ref: 'pod', type: 'POD', name: 'Body' },
    ])
    const preview = await api.previewIsolatedDesign({ bytes: candidate.bytes, name: 'control-check' })
    if (!preview.control_outlines.length || !preview.control_outlines[0].segments.length) throw new Error('Native control outlines missing')
    const view = await api.renderIsolatedViews({ bytes: candidate.bytes, name: 'four-views' }, { length_unit: 'm', cg: [1,0,0], neutral_point: [2,0,0] })
    const blob = new Blob([view.bytes], { type: 'image/png' })
    const url = URL.createObjectURL(blob)
    const image = document.createElement('img')
    image.src = url
    document.body.append(image)
    await image.decode()
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 1024
    const ctx = canvas.getContext('2d')
    ctx.drawImage(image, 0,0)
    const tiles = []
    for (let i = 0; i < 4; i++) {
      const { data } = ctx.getImageData(i % 2 * 512 + 80, Math.floor(i/2) * 512 + 80, 352,352)
      let colored = 0
      for (let p = 0; p < data.length; p += 4) if (data[p] < 190 && data[p+2] > data[p] + 15) colored++
      tiles.push(colored)
    }
    URL.revokeObjectURL(url)
    api.disposeIsolatedEngines()
    return { ...view, bytes: Array.from(view.bytes), tiles, control_segments: preview.control_outlines[0].segments.length, displayed: image.naturalWidth === 1024 }
  })
  assert.equal(evidence.width, 1024)
  assert.equal(evidence.height, 1024)
  assert.ok(evidence.displayed)
  assert.ok(evidence.tiles.every(n => n > 50))
  const bytes = Uint8Array.from(evidence.bytes)
  assert.deepEqual(Array.from(bytes.slice(0,8)), [137,80,78,71,13,10,26,10])
  const path = process.env.WEBVSP_VIEW_PATH ?? '/tmp/webvsp-m3-four-views.png'
  await writeFile(path, bytes)
  delete evidence.bytes
  console.log(JSON.stringify({ ...evidence, png_path: path, png_bytes: bytes.byteLength }))
  await context.close()
} finally { await browser.close() }
