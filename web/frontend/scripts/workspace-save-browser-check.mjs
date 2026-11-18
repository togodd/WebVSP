// Save / Save As through the workspace dialog, against the live WASM engine.
// WEBVSP_TEST_PAGE=http://127.0.0.1:5191/?dualWasmProbe=1 WEBVSP_TEST_CHROMIUM=... node scripts/workspace-save-browser-check.mjs
import assert from 'node:assert/strict'
import { readFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'

const url = new URL(process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5191/?dualWasmProbe=1')
if (!['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)) throw Error('Use a local development server')
const fixture = await readFile(new URL('../../../src/test/py/tests/wing.vsp3', import.meta.url))

const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage({ locale: 'en-US', viewport: { width: 1440, height: 900 } })
  page.setDefaultTimeout(20000)
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  await page.goto(url.href)
  await page.waitForSelector('[data-ready="1"]', { timeout: 45000 })
  await page.waitForFunction(() => 'undefined' !== typeof window.__webvspFileIO)
  await page.evaluate(({ name, b64 }) => window.__webvspFileIO.put(name, b64), { name: 'save-test/wing.vsp3', b64: Buffer.from(fixture).toString('base64') })

  const stat = path => page.evaluate(async p => {
    const { workspaceEngineFs } = await import('/src/api/wasmEngine.ts')
    const fs = await workspaceEngineFs()
    return fs.analyzePath(p).exists ? fs.stat(p).mtime.getTime() : null
  }, path)
  const menu = async item => {
    await page.locator('.m-menubar .menu', { hasText: 'File' }).first().locator('button').first().click()
    await page.getByRole('button', { name: item }).click()
  }

  await menu(/^Open\.\.\./)
  await page.getByRole('combobox', { name: 'Workspace file' }).selectOption({ label: 'save-test/wing.vsp3' })
  await page.getByRole('dialog').getByRole('button', { name: 'Open', exact: true }).click()
  await page.waitForFunction(() => /wing\.vsp3/.test(document.querySelector('.model-context')?.textContent ?? ''))
  console.log('PASS opens a workspace model from File > Open')

  const before = await stat('/work/save-test/wing.vsp3')
  assert.ok(before)
  await page.keyboard.press('Control+s')
  await page.waitForFunction(() => !/Unsaved changes/.test(document.querySelector('.model-context')?.textContent ?? ''))
  const after = await stat('/work/save-test/wing.vsp3')
  assert.ok(after && after >= before, 'Save must leave the model in the workspace')
  assert.equal(await page.getByRole('dialog').count(), 0, 'Save of a workspace model asks no dialog')
  console.log('PASS Ctrl+S saves in place without a dialog')

  await menu(/^Save As\.\.\./)
  await page.getByRole('textbox', { name: 'Workspace filename' }).fill('copy.vsp3')
  await page.getByRole('dialog').getByRole('button', { name: 'Save', exact: true }).click()
  await page.waitForFunction(() => /copy\.vsp3/.test(document.querySelector('.model-context')?.textContent ?? ''))
  assert.ok(await stat('/work/save-test/copy.vsp3'), 'Save As writes into /work')
  assert.match(await page.locator('.model-context').innerText(), /From workspace/)
  console.log('PASS Save As writes a new file and links the model to it')

  await page.reload()
  await page.waitForSelector('[data-ready="1"]', { timeout: 45000 })
  await page.getByTestId('workspace-open').click()
  await page.waitForSelector('.ws-row:has-text("copy.vsp3")', { timeout: 20000 })
  console.log('PASS saved files are restored from browser storage after reload')
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
