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
  const workerResponses = []
  page.on('response', response => {
    if (/\/assets\/sandbox\.worker-[\w-]+\.js/.test(new URL(response.url()).pathname))
      workerResponses.push({ url: response.url(), status: response.status(), headers: response.headers() })
  })
  const isolated = await page.evaluate(async () => {
    const api = window.__webvspIsolated
    const blank = await api.captureBlankDesignBase()
    try {
      const result = await api.runIsolatedPython({ bytes: blank.bytes, name: 'csp-positive' },
        "import openvsp as vsp\ng = vsp.AddGeom('WING')\nvsp.Update()\nprint(vsp.GetGeomTypeName(g))",
        'csp-positive', { solver: false, timeoutMs: 120000 })
      return { ok: true, geometry_count: result.geometry_count, stdout: result.stdout,
        geometry_types: result.geometry_types }
    } catch (error) {
      return { ok: false, message: String(error), code: error.code, stage: error.stage,
        python_executions: error.python_executions, next_action: error.next_action }
    }
  })
  assert.equal(isolated.ok, true, isolated.message)
  assert.equal(isolated.geometry_count, 1)
  assert.match(isolated.stdout, /WING/i)
  const worker = workerResponses.find(item => item.status === 200)
  assert.ok(worker, 'The sandbox worker response was not observed')
  assert.match(worker.headers['content-security-policy'] ?? '', /connect-src[^;]*pyodide/)
  for (const header of ['cross-origin-opener-policy', 'cross-origin-embedder-policy', 'cross-origin-resource-policy'])
    assert.ok(worker.headers[header], `sandbox worker response is missing ${header}`)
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
  // Negative control: strip the sandbox worker CSP in a disposable context and
  // prove user Python is refused with a structured zero-execution diagnostic.
  const negativeContext = await browser.newContext()
  await negativeContext.route(/\/assets\/sandbox\.worker-[\w-]+\.js/, async route => {
    const response = await route.fetch()
    const headers = { ...response.headers() }
    delete headers['content-security-policy']
    await route.fulfill({ response, headers })
  })
  const negativePage = await negativeContext.newPage()
  await negativePage.goto(`${base}/?python=1`, { waitUntil: 'domcontentloaded' })
  await negativePage.waitForFunction(() => window.crossOriginIsolated && window.__webvspIsolated, null, { timeout: 60000 })
  const denied = await negativePage.evaluate(async () => {
    const api = window.__webvspIsolated
    const blank = await api.captureBlankDesignBase()
    try {
      await api.runIsolatedPython({ bytes: blank.bytes, name: 'csp-negative' },
        "import openvsp as vsp\nvsp.AddGeom('WING')", 'csp-negative', { solver: false, timeoutMs: 60000 })
      return { ok: true }
    } catch (error) {
      return { ok: false, message: String(error), code: error.code, stage: error.stage,
        effect_state: error.effect_state, python_executions: error.python_executions,
        python_usage_verified: error.python_usage_verified, next_action: error.next_action }
    }
  })
  await negativeContext.close()
  assert.equal(denied.ok, false, 'A worker without CSP must refuse user Python')
  assert.match(denied.code ?? '', /^CSP_/)
  assert.equal(denied.python_executions, 0)
  assert.equal(denied.python_usage_verified, true)
  assert.ok(denied.next_action)
  // Ambiguous offline/network failure without an observable CSP event must also fail closed.
  const ambiguousContext = await browser.newContext()
  await ambiguousContext.route(/\/assets\/sandbox\.worker-[\w-]+\.js/, async route => {
    const response = await route.fetch()
    const headers = { ...response.headers() }
    delete headers['content-security-policy']
    await route.fulfill({ response, headers })
  })
  await ambiguousContext.route(/__sandbox_network_probe__/, route => route.abort('internetdisconnected'))
  const ambiguousPage = await ambiguousContext.newPage()
  await ambiguousPage.goto(`${base}/?python=1`, { waitUntil: 'domcontentloaded' })
  await ambiguousPage.waitForFunction(() => window.crossOriginIsolated && window.__webvspIsolated, null, { timeout: 60000 })
  const ambiguous = await ambiguousPage.evaluate(async () => {
    const api = window.__webvspIsolated
    const blank = await api.captureBlankDesignBase()
    try {
      await api.runIsolatedPython({ bytes: blank.bytes, name: 'csp-ambiguous' },
        "import openvsp as vsp\nvsp.AddGeom('WING')", 'csp-ambiguous', { solver: false, timeoutMs: 60000 })
      return { ok: true }
    } catch (error) {
      return { ok: false, message: String(error), code: error.code, stage: error.stage,
        effect_state: error.effect_state, python_executions: error.python_executions,
        python_usage_verified: error.python_usage_verified, next_action: error.next_action }
    }
  })
  await ambiguousContext.close()
  assert.equal(ambiguous.ok, false, 'An unverifiable CSP probe must not run user Python')
  assert.equal(ambiguous.code, 'CSP_UNVERIFIED')
  assert.equal(ambiguous.python_executions, 0)
  assert.equal(ambiguous.python_usage_verified, true)
  const result = { crossOriginIsolated: true, engine: true, python: true, host: true, agentThread: true,
    workspace: true, sameOriginHost: true, sandboxCsp: { positive: true, negative: denied.code,
      ambiguous: ambiguous.code, worker_headers: worker.headers, negative_diagnostic: denied,
      ambiguous_diagnostic: ambiguous },
    elapsed_ms: Math.round(performance.now() - start), browser_page_errors: errors,
    browser_console_errors: consoleErrors }
  if (process.env.WEBVSP_EVIDENCE_PATH) await writeFile(process.env.WEBVSP_EVIDENCE_PATH, JSON.stringify(result, null, 2) + '\n')
  console.log(JSON.stringify(result))
} finally {
  await browser.close()
}
