// Actual Agent HTTP/SSE/WS backend and native browser workers, using a local scripted model.
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { mkdtemp, rm, writeFile } from 'node:fs/promises'
import { createServer as createHttpServer } from 'node:http'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium } from 'playwright-core'
import { createServer } from 'vite'

const start = performance.now()
const pageErrors = []
const consoleErrors = []
const home = await mkdtemp(join(tmpdir(), 'webvsp-cancel-'))
const backendRoot = fileURLToPath(new URL('../../../../agent/backend/', import.meta.url))
const frontendRoot = fileURLToPath(new URL('../../', import.meta.url))
const requests = []
const providerErrors = []
let api, frontend, browser, page
let backendLog = ''

function nextTool(messages) {
  const results = messages.filter(message => message.role === 'tool')
  if (!results.length) return ['vsp_inspect', { action: 'live' }]
  const receipt = JSON.parse(results.at(-1).content)
  assert.equal(receipt.ok, true, JSON.stringify(receipt))
  if (results.length === 1) return ['vsp_base', { action: 'live', model_ref: receipt.data.model_ref }]
  if (results.length === 2) return ['vsp_analyze', {
    snapshot_ref: receipt.data.base_ref,
    options: {
      analysis: 'vspaero_sweep',
      conditions: { alpha_start_deg: -4, alpha_end_deg: 16, alpha_points: 41 },
      settings: { WakeNumIter: 80, RootWakeNodes: 64, GeomSet: -1, ThinGeomSet: 0 },
    },
  }]
  assert.fail('The scripted native solve completed before cancellation')
}

const model = createHttpServer(async (request, response) => {
  try {
    assert.equal(request.url, '/v1/chat/completions')
    let body = ''
    for await (const chunk of request) body += chunk
    const input = JSON.parse(body)
    const [name, args] = nextTool(input.messages)
    requests.push({ name, effort: input.reasoning_effort })
    assert.ok(input.tools.some(tool => tool.function.name === name))
    const call = { id: `call_${requests.length}`, type: 'function',
      function: { name, arguments: JSON.stringify(args) } }
    const common = { id: 'chatcmpl-cancel-fixture', model: input.model, created: Math.floor(Date.now() / 1000) }
    if (input.stream) {
      response.writeHead(200, { 'Content-Type': 'text/event-stream' })
      for (const [delta, finish_reason] of [[{ role: 'assistant', tool_calls: [{ index: 0, ...call }] }, null], [{}, 'tool_calls']])
        response.write(`data: ${JSON.stringify({ ...common, object: 'chat.completion.chunk', choices: [{ index: 0, delta, finish_reason }] })}\n\n`)
      response.end('data: [DONE]\n\n')
    } else {
      response.writeHead(200, { 'Content-Type': 'application/json' })
      response.end(JSON.stringify({ ...common, object: 'chat.completion', choices: [
        { index: 0, message: { role: 'assistant', content: null, tool_calls: [call] }, finish_reason: 'tool_calls' },
      ], usage: { prompt_tokens: 1, completion_tokens: 1, total_tokens: 2 } }))
    }
  } catch (error) {
    providerErrors.push(String(error))
    response.writeHead(400)
    response.end()
  }
})
try {
  model.listen(0, '127.0.0.1')
  await once(model, 'listening')
  const providerUrl = `http://127.0.0.1:${model.address().port}/v1`
  api = spawn(join(backendRoot, '.venv/bin/python'), [
    '-m', 'uvicorn', 'app.api.main:create_app', '--factory', '--host', '127.0.0.1', '--port', '0',
    '--timeout-graceful-shutdown', '3', '--no-access-log',
  ], { cwd: backendRoot, stdio: ['ignore', 'ignore', 'pipe'], env: {
    ...process.env, WEBVSP_AGENT_HOME: home, WEBVSP_AGENT_LLM_BASE_URL: providerUrl,
    WEBVSP_AGENT_LLM_MODEL: 'local-cancel-fixture', WEBVSP_AGENT_LLM_API_KEY: 'local-fixture',
    WEBVSP_AGENT_REASONING_EFFORT: 'none', WEBVSP_AGENT_REASONING_DESIGN: 'low',
    WEBVSP_AGENT_TRACE_AUDIT: '0', LANGSMITH_TRACING: 'false', WEBVSP_DISABLE_AUTO_MEMORY: '1',
    WEBVSP_AGENT_FIXED_PROVIDER: '1', NO_PROXY: '127.0.0.1,localhost', no_proxy: '127.0.0.1,localhost',
  } })
  api.stderr.setEncoding('utf8').on('data', data => { backendLog = (backendLog + data).slice(-12000) })
  const deadline = Date.now() + 15000
  while (!backendLog.includes('Uvicorn running on') && api.exitCode === null && Date.now() < deadline) await delay(50)
  const backendUrl = backendLog.match(/Uvicorn running on (http:\/\/127\.0\.0\.1:\d+)/)?.[1]
  assert.ok(backendUrl, backendLog)
  frontend = await createServer({
    root: frontendRoot, logLevel: 'warn',
    server: { host: '127.0.0.1', port: 0, hmr: false, watch: null,
      proxy: { '/api': backendUrl, '/ws': { target: backendUrl, ws: true } } },
  })
  await frontend.listen()
  browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM,
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--enable-unsafe-swiftshader'] })
  page = await browser.newPage()
  page.on('pageerror', error => pageErrors.push(error.message))
  page.on('console', message => { if (message.type() === 'error') consoleErrors.push(message.text()) })
  await page.addInitScript(() => {
    localStorage.setItem('webvsp.agent.base', window.location.origin)
    localStorage.setItem('webvsp-locale', 'en')
    const active = new Map()
    const cancelMessages = []
    const terminated = []
    const NativeSocket = window.WebSocket
    const NativeWorker = window.Worker
    window.__cancelEvidence = { active, cancelMessages, terminated }
    window.WebSocket = class extends NativeSocket {
      constructor(...args) {
        super(...args)
        this.addEventListener('message', ({ data }) => {
          try {
            const frame = JSON.parse(data)
            if (frame.type === 'cancel') cancelMessages.push({ id: frame.id, time: performance.now() })
          } catch { /* Unrelated socket payload. */ }
        })
      }
    }
    window.Worker = class extends NativeWorker {
      constructor(url, options) {
        super(url, options)
        if (String(url).includes('program.worker.js')) active.set(this, 'program')
        else if (options?.name === 'WebVSP isolated engine') active.set(this, 'isolated')
      }
      terminate() {
        const kind = active.get(this)
        if (kind) terminated.push({ kind, time: performance.now() })
        active.delete(this)
        super.terminate()
      }
    }
  })
  await page.goto(`${frontend.resolvedUrls.local[0]}?python=1`, { waitUntil: 'domcontentloaded' })
  await page.waitForFunction(() => window.__webvspIsolated && window.__webvspFileIO && document.querySelector('[data-ready="1"]'))
  await page.evaluate(async () => {
    const isolated = window.__webvspIsolated
    const base = await isolated.captureBlankDesignBase()
    const wing = await isolated.runIsolatedPython({ bytes: base.bytes, name: 'blank' }, `
vk.add_wing('Wing', 4, 2, taper=.62, sweep_le_deg=8, airfoil='2412')
vk.configure_vspaero(mode='vlm', sref=2, bref=4, cref=.52, xcg=.2, vinf=25, mach=.0735)
`, 'cancel-fixture')
    isolated.disposeIsolatedEngines()
    await window.__webvspFileIO.put('cancel-fixture.vsp3', btoa(String.fromCharCode(...wing.bytes)))
    await window.__webvspFileIO.openModel('/work/cancel-fixture.vsp3')
    window.__cancelEvidence.terminated.length = 0
  })
  await page.getByTestId('agent-open').click()
  await page.getByTestId('agent-input').fill('Analyze the open model with native VSPAERO.')
  const send = page.getByTestId('agent-send')
  const queued = page.waitForResponse(response => response.url().endsWith('/turns') && response.status() === 202)
  await send.click()
  const { run, thread_id: threadId } = await (await queued).json()
  const status = await page.waitForFunction(() => {
    const kinds = [...window.__cancelEvidence.active.values()]
    return kinds.includes('isolated') && kinds.includes('program')
  }, undefined, { timeout: 40000 })
  assert.ok(await status.jsonValue())
  await page.locator('.wb-solver-stream').getByText('VSPAERO solving').waitFor({ timeout: 5000 })
  const before = await page.evaluate(() => performance.now())
  const stopped = page.waitForResponse(response => new URL(response.url()).pathname.endsWith('/stop'))
  await page.getByRole('button', { name: 'Stop this turn' }).click()
  assert.ok((await stopped).ok())
  await page.waitForFunction(() => {
    const { active, cancelMessages, terminated } = window.__cancelEvidence
    return cancelMessages.length > 0 && active.size === 0 &&
      ['program', 'isolated'].every(kind => terminated.some(item => item.kind === kind))
  }, undefined, { timeout: 5000 })
  const measured = await page.evaluate(start => {
    const { cancelMessages, terminated, active } = window.__cancelEvidence
    return { stop_to_last_terminate_ms: Math.round(Math.max(...terminated.map(item => item.time)) - start),
      cancel_to_last_terminate_ms: Math.round(Math.max(...terminated.map(item => item.time)) - cancelMessages[0].time),
      active_workers: active.size, terminated: terminated.map(item => item.kind) }
  }, before)
  assert.ok(measured.stop_to_last_terminate_ms < 1000, JSON.stringify(measured))
  assert.equal((await fetch(`${backendUrl}/api/agent3/runs/${run.id}`).then(res => res.json())).status, 'cancelled')
  await page.locator('.wb-resume-bar').getByTestId('wb-resume').waitFor()
  assert.equal(await page.getByTestId('wb-cad-header').getByTestId('wb-resume').count(), 0)
  const { events } = await fetch(`${backendUrl}/api/agent3/threads/${threadId}`).then(res => res.json())
  const analysis = events.find(event => event.type === 'tool_call' && event.payload.tool === 'vsp_analyze')
  assert.ok(events.some(event => event.type === 'tool_progress' && event.payload.stage === 'solver' &&
    event.payload.call_id === analysis?.payload.call_id))
  assert.ok(events.some(event => event.type === 'run_state' && event.payload.reasoning_effort === 'none'))
  assert.deepEqual(requests, ['vsp_inspect', 'vsp_base', 'vsp_analyze'].map(name => ({ name, effort: 'none' })))
  const group = page.locator('.wb-light-tools').filter({ hasText: 'Prepare isolated model' }).first()
  await group.locator('summary').first().click()
  await group.locator('[data-tool="model_inspect"] summary').click()
  await group.getByText('Arguments', { exact: true }).waitFor()
  assert.deepEqual(providerErrors, [])
  assert.deepEqual(pageErrors, [])
  assert.deepEqual(consoleErrors, [])
  const result = { ...measured, backend_run: 'cancelled', resume_in_composer: true, folded_tools_expand: true, model_requests: requests,
    elapsed_ms: Math.round(performance.now() - start), browser_page_errors: pageErrors, browser_console_errors: consoleErrors }
  const evidence = process.env.WEBVSP_EVIDENCE_PATH
  if (evidence) await writeFile(evidence, JSON.stringify(result, null, 2) + '\n')
  console.log(JSON.stringify(result))
} catch (error) {
  if (providerErrors.length) console.error(providerErrors)
  if (page && !page.isClosed()) console.error((await page.locator('.wb-stream').textContent({ timeout: 1000 }).catch(() => '')).slice(-1800))
  throw error
} finally {
  await browser?.close()
  await frontend?.close()
  if (api && api.exitCode === null && api.signalCode === null) {
    const exit = once(api, 'exit')
    api.kill('SIGTERM')
    await Promise.race([exit, delay(5000, null, { ref: false }).then(() => {
      if (api.exitCode === null && api.signalCode === null) api.kill('SIGKILL')
    })])
    await exit
  }
  model.closeAllConnections()
  model.close()
  await rm(home, { force: true, recursive: true })
}
