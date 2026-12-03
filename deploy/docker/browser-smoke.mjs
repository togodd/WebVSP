// Disposable browser context: verifies the production page without user profile data.
// Requires npm ci in web/frontend and WEBVSP_TEST_CHROMIUM (or Playwright's installed browser).
import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { createRequire } from 'node:module'
const require = createRequire(new URL('../../web/frontend/package.json', import.meta.url))
const { chromium } = require('playwright-core')
const base = process.argv[2] ?? 'http://127.0.0.1:8090'
const start = performance.now()
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, headless: true, args: ['--no-sandbox', '--disable-dev-shm-usage', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage()
  const errors = []
  const consoleErrors = []
  const sockets = []
  page.on('websocket', socket => sockets.push(socket.url()))
  page.on('console', message => { if (message.type() === 'error') consoleErrors.push(message.text()) })
  page.on('pageerror', error => errors.push(error.message))
  await page.goto(`${base}/?python=1`, { waitUntil: 'domcontentloaded' })
  await page.waitForFunction(() => window.crossOriginIsolated && window.__webvspEngine && window.__runPython, null, { timeout: 60000 })
  await page.evaluate(() => window.__webvspEngine.request('GET', '/model'))
  const python = await page.evaluate(() => window.__runPython("import openvsp as vsp\ng = vsp.AddGeom('WING')\nvsp.Update()\nvsp.GetGeomTypeName(g).upper() == 'WING'"))
  assert.equal(python, true)
  await page.evaluate(async () => {
    await window.__webvspFileIO.put('smoke-a.txt', btoa('workspace A'))
    await window.__webvspFileIO.put('smoke-b.txt', btoa('workspace B'))
  })
  await page.getByTestId('workspace-open').click()
  const row = name => page.getByTestId(`ws-row-${name}`)
  await row('smoke-a.txt').waitFor()
  await row('smoke-a.txt').click()
  await row('smoke-b.txt').click({ modifiers: ['Control'] })
  assert.equal(await page.locator('.ws-row[aria-selected="true"]').count(), 2)
  await row('smoke-b.txt').press('F2')
  await page.getByTestId('ws-rename-input').fill('smoke-renamed.txt')
  await page.getByTestId('ws-rename-input').press('Enter')
  await row('smoke-renamed.txt').waitFor()
  await row('smoke-renamed.txt').click({ button: 'right' })
  await page.getByTestId('ws-menu-copy').waitFor()
  await page.getByRole('menu').press('Escape')
  assert.equal(await page.getByRole('menu').count(), 0)
  await page.getByTestId('ws-new-folder').click()
  await page.getByTestId('ws-rename-input').fill('smoke-folder')
  await page.getByTestId('ws-rename-input').press('Enter')
  await row('smoke-folder').waitFor()
  await row('smoke-a.txt').click()
  await row('smoke-renamed.txt').click({ modifiers: ['Control'] })
  await row('smoke-renamed.txt').press('Delete')
  await page.locator('.ws-confirm button.danger').click()
  await row('smoke-a.txt').waitFor({ state: 'detached' })
  await row('smoke-renamed.txt').waitFor({ state: 'detached' })
  await page.reload()
  await page.waitForFunction(() => window.__webvspFileIO && document.querySelector('[data-ready="1"]'))
  assert.equal(await page.evaluate(() => window.__webvspFileIO.stat('/work/smoke-a.txt')), null)
  assert.ok(await page.evaluate(() => window.__webvspFileIO.stat('/work/smoke-folder')))
  const health = await page.evaluate(async () => (await fetch('/api/health')).json())
  assert.equal(health.status, 'ok')
  const hostSocket = new URL('/ws/host', base)
  hostSocket.protocol = hostSocket.protocol === 'https:' ? 'wss:' : 'ws:'
  assert.ok(sockets.includes(hostSocket.href), 'The native host bridge must connect through the page origin')
  await page.waitForFunction(async () => (await (await fetch('/api/health')).json()).host === true, null, { timeout: 30000 })
  const threadCheck = await page.evaluate(async () => {
    const projects = await (await fetch('/api/projects')).json()
    assertArray(projects)
    if (!projects.length) return { ok: true, emptyProjectStore: true }
    const response = await fetch(`/api/agent3/threads${projects[0] ? `?project_id=${encodeURIComponent(projects[0].id)}` : ''}`)
    const threads = await response.json()
    assertArray(threads)
    if (threads[0]) {
      const detail = await fetch(`/api/agent3/threads/${encodeURIComponent(threads[0].id)}`)
      if (!detail.ok) throw new Error('Cannot read historical Agent thread')
    }
    return { ok: response.ok }
    function assertArray(value) { if (!Array.isArray(value)) throw new Error('Expected API list') }
  })
  assert.equal(threadCheck.ok, true)
  assert.deepEqual(errors, [])
  assert.deepEqual(consoleErrors, [])
  const result = { crossOriginIsolated: true, engine: true, python: true, host: true, agentThread: true,
    workspace: true, sameOriginHost: true, elapsed_ms: Math.round(performance.now() - start), browser_page_errors: errors,
    browser_console_errors: consoleErrors }
  if (process.env.WEBVSP_EVIDENCE_PATH) await writeFile(process.env.WEBVSP_EVIDENCE_PATH, JSON.stringify(result, null, 2) + '\n')
  console.log(JSON.stringify(result))
} finally {
  await browser.close()
}
