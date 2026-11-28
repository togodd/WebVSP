// One real Agent task per tool change. Not a model benchmark: it proves the
// current source still lets the Agent reach the intended tool family and never
// offers a removed one. Requires a disposable backend on :8765 and Vite on :5197.
import assert from 'node:assert/strict'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { basename, join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium } from 'playwright-core'

const [out, fixture, task, forbidden = 'candidate.', expected = 'design_'] = process.argv.slice(2)
const pageOrigin = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5197'
const apiOrigin = process.env.WEBVSP_AGENT_API ?? 'http://127.0.0.1:8765'
const wsOrigin = apiOrigin.replace(/^http/, 'ws')
const approveTools = new Set((process.env.WEBVSP_TEST_APPROVE ?? '').split(',').map(item => item.trim()).filter(Boolean))
assert.ok(out && fixture && task, 'Usage: agent-tool-smoke.mjs <new-dir> <fixture.vsp3> <task> [forbidden-prefix] [expected-prefix]')
assert.ok(process.env.WEBVSP_TEST_CHROMIUM, 'Set WEBVSP_TEST_CHROMIUM')
const pageUrl = new URL(pageOrigin)
const apiUrl = new URL(apiOrigin)
assert.equal(pageUrl.hostname, '127.0.0.1')
assert.equal(apiUrl.hostname, '127.0.0.1')
await mkdir(out, { recursive: true, mode: 0o700 })
const api = async (path, body) => {
  const response = await fetch(new URL(path, apiOrigin), { redirect: 'error', signal: AbortSignal.timeout(60000),
    ...(body === undefined ? {} : { method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body) }) })
  assert.ok(response.ok, `${path}: HTTP ${response.status}`)
  return response.json()
}
const bytes = await readFile(fixture)
const name = basename(fixture)
const project = await api('/api/projects', { name: `Tool smoke ${name} ${Date.now()}` })
const context = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM,
  args: ['--no-sandbox', '--enable-unsafe-swiftshader', '--disable-background-networking', '--no-proxy-server'] })
  .then(browser => browser.newContext({ locale: 'zh-CN', serviceWorkers: 'block' }))
await context.addInitScript(projectId => localStorage.setItem('webvsp.agent.project', projectId), project.id)
await context.route('**/*', route => {
  const request = route.request(), url = new URL(request.url())
  if (url.origin === apiOrigin) return route.continue()
  if (url.origin === pageOrigin && request.method() === 'GET') return route.continue()
  return route.abort()
})
await context.routeWebSocket(url => url.origin !== wsOrigin, socket => socket.close())
const page = await context.newPage()
try {
  await page.goto(new URL('/?dualWasmProbe=1', pageOrigin).href)
  await page.waitForFunction(() => crossOriginIsolated && window.__webvspFileIO && document.querySelector('[data-ready="1"]'),
    null, { timeout: 60000 })
  await page.evaluate(async ({ name, b64 }) => {
    const io = window.__webvspFileIO
    await io.ready()
    await io.put(name, b64)
    await io.openModel(`/work/${name}`)
  }, { name, b64: bytes.toString('base64') })
  // Opening resolves before a large model has necessarily settled. Wait for the
  // engine itself, otherwise the first model_inspect competes with the load.
  await page.waitForFunction(async () => {
    try {
      const info = await window.__webvspEngine?.request('GET', '/model')
      return Boolean(info && Array.isArray(info.geoms))
    } catch { return false }
  }, null, { timeout: 180000, polling: 1000 })
  const session = await page.evaluate(() => window.__webvspFileIO.sessionId())
  for (let i = 0; i < 80 && !(await api('/api/health')).host; i++) await delay(250)
  assert.equal((await api('/api/health')).host, true, 'The page did not connect to the Agent backend')
  const thread = await api('/api/agent3/threads', { project_id: project.id })
  const threadPath = `/api/agent3/threads/${thread.id}`
  const run = (await api(`${threadPath}/turns`, { text: task, browser_session_id: session })).run
  const started = Date.now()
  let state, snapshot
  const handledApprovals = new Set()
  for (;;) {
    state = await api(`/api/agent3/runs/${run.id}`)
    if (['done', 'failed', 'cancelled'].includes(state.status)) break
    // The run stays "running"; the thread carries waiting_approval. Poll the thread
    // for pending cards instead of assuming the run status mirrors it.
    snapshot = await api(threadPath)
    const decided = new Set(snapshot.events.filter(event => event.type === 'approval_decided')
      .map(event => event.payload.approval_id))
    for (const event of snapshot.events.filter(event => event.type === 'approval_requested')) {
      const approvalId = event.payload.approval_id
      if (!approvalId || decided.has(approvalId) || handledApprovals.has(approvalId)) continue
      handledApprovals.add(approvalId)
      const toolName = String(event.payload.tool ?? '').replaceAll('.', '_')
      const approved = approveTools.has(toolName)
      await api(`/api/agent3/approvals/${approvalId}`, { approved, scope: 'once' }).catch(() => {})
    }
    if (snapshot.thread.status === 'waiting_question') break
    assert.ok(Date.now() - started < 900000, 'Tool smoke timed out')
    await delay(500)
  }
  snapshot = await api(threadPath)
  const events = snapshot.events.filter(event => event.run_id === run.id)
  const calls = events.filter(event => event.type === 'tool_call').map(event => event.payload.tool)
  const assistant = events.filter(event => event.type === 'assistant_message').at(-1)?.payload?.content ?? ''
  const issues = []
  if (state.status !== 'done') issues.push(`run-${state.status}`)
  if (calls.some(tool => String(tool).startsWith(forbidden))) issues.push(`removed-tool-called:${calls.find(tool => String(tool).startsWith(forbidden))}`)
  if (!calls.some(tool => String(tool).replaceAll('.', '_').startsWith(expected))) issues.push(`expected-family-not-used:${expected}`)
  const result = { project: project.id, thread: thread.id, run: run.id, status: state.status,
    tool_calls: calls, issues, assistant }
  await writeFile(join(out, 'smoke.json'), JSON.stringify({ ...result, events }, null, 2) + '\n', { flag: 'wx' })
  console.log(JSON.stringify(result, null, 2))
  if (issues.length) process.exitCode = 2
} finally {
  await page.close().catch(() => {})
  await context.close()
  await context.browser()?.close().catch(() => {})
}
