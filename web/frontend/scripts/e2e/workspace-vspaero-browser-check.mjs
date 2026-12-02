// Runs VSPAERO from the mirrored GUI and checks its results land in /work.
// WEBVSP_TEST_PAGE=http://127.0.0.1:5191/?python=1 WEBVSP_TEST_CHROMIUM=... node scripts/e2e/workspace-vspaero-browser-check.mjs
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const url = new URL(process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5191/?python=1')
if (!['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)) throw Error('Use a local development server')
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox', '--disable-dev-shm-usage', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage({ locale: 'en-US', viewport: { width: 1440, height: 900 } })
  page.setDefaultTimeout(30000)
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  await page.goto(url.href)
  await page.waitForSelector('[data-ready="1"]', { timeout: 45000 })
  await page.evaluate(() => window.__webvspEngine.request('POST', '/geoms', { type: 'WING' }))

  const menu = async (top, path) => {
    await page.locator('.m-menubar .menu', { hasText: top }).first().locator('button').first().click()
    for (const label of path) await page.getByRole('button', { name: label }).first().click()
  }
  await menu('File', [/^Save As\.\.\./])
  await page.getByRole('textbox', { name: 'Workspace filename' }).fill('aero-case.vsp3')
  await page.getByRole('dialog').getByRole('button', { name: 'Save', exact: true }).click()
  await page.waitForFunction(() => /aero-case\.vsp3/.test(document.querySelector('.model-context')?.textContent ?? ''))

  await menu('Analysis', [/^Aero/, /^VSPAERO\.\.\./])
  const launch = page.getByRole('button', { name: 'Launch Solver', exact: true })
  await launch.waitFor({ timeout: 30000 })
  await launch.click()

  const files = async () => page.evaluate(async () => {
    const { workspaceEngineFs } = await import('/src/api/wasmEngine.ts')
    return (await workspaceEngineFs()).readdir('/work')
  })
  let names = []
  const deadline = Date.now() + 240000
  do {
    names = await files()
    if (names.some(n => n.endsWith('.adb'))) break
    await page.waitForTimeout(500)
  } while (Date.now() < deadline)
  assert.ok(names.some(n => n.endsWith('aero-case.adb')), 'VSPAERO wrote no .adb in /work: ' + names.join(','))
  console.log('PASS VSPAERO finished and wrote its results into /work')

  const openWorkspace = async () => {
    const button = page.getByTestId('workspace-open')
    if (await button.getAttribute('aria-selected') !== 'true') await button.click()
    await page.locator('#right-pane-workspace').waitFor({ state: 'visible', timeout: 20000 })
  }
  await openWorkspace()
  await page.reload()
  await page.waitForSelector('[data-ready="1"]', { timeout: 45000 })
  await openWorkspace()
  const afterReload = await files()
  assert.ok(afterReload.some(name => name.endsWith('aero-case.adb')),
    'The solver result did not survive a reload: ' + afterReload.join(','))
  console.log('PASS the solver result survives a reload')
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
