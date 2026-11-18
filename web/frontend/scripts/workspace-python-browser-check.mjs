// Python shares the engine's /work (plain open, pathlib, NumPy), and it survives a reload.
// WEBVSP_TEST_PAGE=http://127.0.0.1:5191/?dualWasmProbe=1 WEBVSP_TEST_CHROMIUM=... node scripts/workspace-python-browser-check.mjs
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const url = new URL(process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5191/?dualWasmProbe=1')
if (!['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)) throw Error('Use a local development server')
const script = `import openvsp as vsp
from pathlib import Path
import numpy as np
vsp.AddGeom('WING')
vsp.WriteVSPFile('py-src.vsp3')
with open('py-src.vsp3', 'rb') as f:
    Path('py-copy.vsp3').write_bytes(f.read())
vsp.ReadVSPFile('py-copy.vsp3')
assert len(vsp.FindGeoms()) == 1
values = np.arange(3 * 1024 * 1024, dtype=np.int32)
np.save('py-array.npy', values)
assert np.array_equal(np.load('py-array.npy'), values)
True`

const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage({ locale: 'en-US', viewport: { width: 1440, height: 900 } })
  page.setDefaultTimeout(45000)
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  const ready = () => page.waitForFunction(() => !!window.__runPython && !!document.querySelector('[data-ready="1"]'))
  await page.goto(url.href)
  await ready()
  assert.equal(await page.evaluate(code => window.__runPython(code), script), true)
  console.log('PASS Python and OpenVSP exchanged files in one run')

  await page.getByTestId('workspace-open').click()
  await page.waitForSelector('.ws-row:has-text("py-copy.vsp3")', { timeout: 20000 })
  await page.waitForSelector('.ws-row:has-text("py-array.npy")', { timeout: 20000 })
  console.log('PASS the Python output appears in the Workspace list')

  await page.reload()
  await ready()
  await page.getByTestId('workspace-open').click()
  await page.waitForSelector('.ws-row:has-text("py-copy.vsp3")', { timeout: 20000 })
  await page.waitForSelector('.ws-row:has-text("py-array.npy")', { timeout: 20000 })
  console.log('PASS the Python output survives a reload')
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
