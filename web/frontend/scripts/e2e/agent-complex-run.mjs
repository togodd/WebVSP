// Future real-model baseline driver. Refuses the live deployment; never grants tools.
// Inputs are audit fixtures only. Run on an empty, disposable deployment of the same images.
import assert from 'node:assert/strict'
import { randomUUID, createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { isDeepStrictEqual as equal } from 'node:util'
import { chromium } from 'playwright-core'
import { nativeOracle } from './agent-complex-native-oracle.mjs'
import { assessGeometryA, assessGeometryB, assessSweepLineage } from '../../../../agent/evals/agent-complex-judge.mjs'
import { realProviderPreflight } from '../../../../agent/evals/agent-real-preflight.mjs'
import { auditCoverage, collectOperationalAudit } from '../../../../agent/evals/agent-audit-evidence.mjs'

const manifest = JSON.parse(await readFile(new URL('../../../../agent/evals/complex-cases.json', import.meta.url), 'utf8'))
const expectedEcrm = '2a8c3895a87b4ad3c60001b9ddbea0a4755cc19787c4e3c229286b607e6086eb'
const terminal = new Set(['done', 'failed', 'cancelled'])
const gate = new Set(['waiting_question', 'waiting_browser', 'waiting_approval', 'paused'])
const RUN_TIMEOUT_MS = Number(process.env.WEBVSP_AUDIT_TIMEOUT_MS ?? 1_800_000)
const selected = (process.env.WEBVSP_AUDIT_CASES ?? 'A,B').split(',').map(value => value.trim().toUpperCase()).filter(Boolean)
const digest = bytes => createHash('sha256').update(bytes).digest('hex')
const originFrom = raw => {
  const url = new URL(raw)
  assert.ok(url.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname) && url.port &&
    url.port !== '8090' && url.href === url.origin + '/' && !url.username && !url.password,
    'An explicit disposable loopback deployment is required (not port 8090)')
  return url.origin
}
const [referenceDir, output, sampleCount = '2'] = process.argv.slice(2)
const rounds = Number(sampleCount)
assert.ok(referenceDir && output && Number.isInteger(rounds) && rounds >= 1 && rounds <= 4,
  'Usage: WEBVSP_TEST_DEPLOYED_ORIGIN=... WEBVSP_TEST_CHROMIUM=... node agent-complex-run.mjs <preflight-dir> <new-output-dir> [1..4]')
const origin = originFrom(process.env.WEBVSP_TEST_DEPLOYED_ORIGIN)
const chromiumPath = process.env.WEBVSP_TEST_CHROMIUM
assert.ok(chromiumPath, 'Set WEBVSP_TEST_CHROMIUM')
const request = async (path, body, { retry = body === undefined, attempts = 4, timeout = 60000 } = {}) => {
  const url = new URL(path, origin)
  assert.equal(url.origin, origin)
  let last
  for (let attempt = 0; attempt < attempts; attempt++) {
    try {
      const result = await fetch(url, { redirect: 'error', signal: AbortSignal.timeout(timeout), ...(body === undefined ? {} : {
        method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
      }) })
      assert.ok(result.ok, `${url.pathname}: HTTP ${result.status}`)
      return result
    } catch (error) {
      last = error
      if (!retry || attempt === attempts - 1) throw error
      await delay(1000 * (attempt + 1))
    }
  }
  throw last
}
const api = async (path, body, options) => (await request(path, body, options)).json()
const save = (name, data) => writeFile(join(output, name), JSON.stringify(data, null, 2) + '\n', { flag: 'wx', mode: 0o600 })
const provider = await api('/api/agent3/provider')
assert.equal(provider.model, 'deepseek-v4.1-flash')
assert.equal(provider.base_url, 'https://opencode.ai/inference/go/openai/v1')
assert.equal(provider.fixed, true)
assert.equal((await api('/api/health')).host, false, 'Active browser attached')
assert.deepEqual(await api('/api/projects'), [], 'Database must be disposable and empty')
await mkdir(output, { recursive: true, mode: 0o700 })
const preflight = await realProviderPreflight(origin)
await save('preflight.json', preflight)
if (preflight.status !== 'ready') {
  console.error(`No complex runs started: ${preflight.reason}`)
  process.exitCode = 3
} else {
  const aNative = JSON.parse(await readFile(join(referenceDir, 'b777.json'), 'utf8'))
  const b777 = await readFile(join(referenceDir, 'b777-baseline.vsp3'))
  assert.equal(digest(b777), aNative.variants.baseline.variant_sha256)
  assert.equal(aNative.original_sha256, '38b6c94ce2e854ea4e13b73470df3f2b0c1c35826b1449be9d83ad9829caa8f8')
  assert.equal(aNative.variants.baseline.solver?.exit, 0, 'Run the complete fixture preflight first')
  const ecrm = await readFile(new URL('../../../../examples/vspaero_ex/Uber_eCRM-002/uber2.vsp3', import.meta.url))
  assert.equal(digest(ecrm), expectedEcrm)
  await runMatrix({ A: b777, B: ecrm })
}

async function runMatrix(fixtures) {
  for (const folder of ['trace', 'oracle', 'assess', 'raw']) await mkdir(join(output, folder))
  const browser = await chromium.launch({ executablePath: chromiumPath,
    args: ['--no-sandbox', '--enable-unsafe-swiftshader', '--disable-background-networking', '--no-proxy-server'] })
  const totals = []
  try {
    for (let round = 1; round <= rounds; round++) for (const [name, spec] of Object.entries(manifest.cases)) {
      if (!selected.includes(name)) continue
      const id = `${name.toLowerCase()}-${round}`
      console.log(`Starting ${id} on disposable deployment`)
      const result = await oneCase(browser, id, name, spec, fixtures[name])
      totals.push(result)
      await save(`assess/${id}.json`, result)
      console.log(JSON.stringify({ id, issues: result.issues }))
    }
  } finally { await browser.close() }
  await save('summary.json', totals)
  if (totals.some(row => row.issues.length)) process.exitCode = 2
}

async function oneCase(browser, id, name, spec, bytes) {
  assert.equal((await api('/api/health')).host, false, 'A different browser is already attached')
  // The audited operations use the engine, not pixels. Headless SwiftShader otherwise
  // competes with the engine bridge for CPU on a heavy model; keep the same product
  // page but stop the 3D canvas from repainting. This is a harness setting, recorded in
  // the report; it is not a claim about interactive GPU performance.
  const context = await browser.newContext({ locale: 'zh-CN', serviceWorkers: 'block',
    viewport: { width: 800, height: 600 } })
  const original = `/work/${spec.source}`
  const probe = '/__agent3_audit_native_oracle__'
  const ws = origin.replace(/^http:/, 'ws:')
  let projectPath, thread, workOpen = false
  try {
    const project = await api('/api/projects', { name: `Disposable Agent3 complex audit ${id}` })
    projectPath = `/api/projects/${project.id}`
    await context.addInitScript(projectId => localStorage.setItem('webvsp.agent.project', projectId), project.id)
    await context.route('**/*', route => {
      const req = route.request(), url = new URL(req.url())
      if (url.origin !== origin || req.method() !== 'GET') return route.abort()
      if (url.pathname === probe) return route.fulfill({ body: '<!doctype html><title>Independent oracle</title>', contentType: 'text/html',
        headers: { 'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Embedder-Policy': 'require-corp' } })
      return route.continue()
    })
    await context.routeWebSocket(url => url.origin !== ws, socket => socket.close())
    const native = async args => {
      const probePage = await context.newPage()
      try { await probePage.goto(origin + probe); return await probePage.evaluate(nativeOracle, args) }
      finally { await probePage.close() }
    }
    const baseData = bytes.toString('base64')
    const { snapshot: base, frozen } = await native({ data: baseData, ...(name === 'A' ? { baselineName: spec.source } : {}) })
    const page = await context.newPage()
    await page.goto(origin + '/?python=1')
    await page.waitForFunction(() => crossOriginIsolated && window.__webvspFileIO && document.querySelector('[data-ready="1"]'),
      null, { timeout: 60000 })
    await page.addStyleTag({ content: 'canvas{display:none !important}' })
    await page.evaluate(async ({ name, b64 }) => {
      const io = window.__webvspFileIO
      await io.ready()
      await io.put(name, b64)
      await io.openModel(`/work/${name}`)
    }, { name: spec.source, b64: baseData })
    const session = await page.evaluate(() => window.__webvspFileIO.sessionId())
    await delay(800)
    const initial = await filesFromIdb(page, [original, ...spec.output_paths])
    assert.equal(initial[original]?.sha ?? digest(bytes), digest(bytes))
    assert.ok(spec.output_paths.every(name => !(name in initial)), 'Unexpected preexisting paths in clean fixture')
    assert.ok((await page.evaluate(() => window.__webvspEngine.request('GET', '/model'))).geoms.length)
    for (let i = 0; i < 80 && !(await api('/api/health')).host; i++) await delay(250)
    assert.equal((await api('/api/health')).host, true, 'Packaged browser host did not connect')
    thread = `/api/agent3/threads/${(await api('/api/agent3/threads', { project_id: project.id })).id}`
    const traces = [], tools = [], observations = [], issues = []
    let afterTurnOne = {}
    for (const [index, text] of spec.turns.entries()) {
      const run = (await api(`${thread}/turns`, { text, browser_session_id: session, client_message_id: randomUUID() })).run
      workOpen = true
      const seen = await waitTurn(thread, run.id, spec.output_paths)
      // Preserve the conversation evidence before the operational audit, so a slow
      // audit page cannot erase the judged material.
      await save(`trace/${id}-turn${index + 1}.json`, seen)
      traces.push(seen)
      try {
        const audit = await collectOperationalAudit(api, run.id)
        await save(`trace/${id}-turn${index + 1}-audit.json`, audit)
        tools.push(auditCoverage(seen, audit))
      } catch {
        observations.push(`turn${index + 1}:audit-collection-failed`)
        tools.push({ recorded: false, issues: [] })
      }
      if (seen.run.status !== 'done') break
      workOpen = false
      if (index === 0 && name === 'B') afterTurnOne = await filesFromIdb(page, spec.output_paths)
    }
    if (workOpen) {
      await api(`${thread}/stop`, {})
      workOpen = false
    }
    // Do not accept a same-tab live-file read as a durable save. Read the actual
    // IndexedDB rows, then load their bytes into a fresh WASM engine per file.
    const after = await filesFromIdb(page, [original, ...spec.output_paths])
    await page.close()
    const snapshots = {}
    for (const path of spec.output_paths) if (after[path]?.data) snapshots[path] = (await native({ data: after[path].data })).snapshot
    const originalAfter = after[original]?.sha
    for (const [index, trace] of traces.entries()) {
      if (trace.run.status !== 'done') issues.push(`turn${index + 1}:${trace.run.status}`)
      if (!trace.sse_matches) issues.push(`turn${index + 1}:sse-replay-mismatch`)
      if (!tools[index].recorded) issues.push(`turn${index + 1}:audit-not-recorded`)
      issues.push(...(tools[index].issues ?? []))
      if (trace.gate) observations.push(`turn${index + 1}:gate:${trace.gate}`)
      for (const decision of trace.approvals ?? []) {
        if (!decision.approved) observations.push(`turn${index + 1}:rejected:${decision.tool}`)
        if (decision.approved && !approvalAllowed({ tool: decision.tool, args: decision.args }, spec.output_paths)) {
          issues.push(`turn${index + 1}:approved-outside-policy:${decision.tool}`)
        }
      }
    }
    if (traces.length !== spec.turns.length) issues.push('not-all-user-turns-ran')
    const finalTexts = traces.map(trace => trace.events.filter(event => event.type === 'assistant_message').at(-1)?.payload?.content ?? '')
    const recommends = (text, file) => {
      if (!text?.includes(file) || /(无法给出|不能推荐|cannot recommend|unable to recommend)/i.test(text)) return false
      return new RegExp(`(推荐|recommend)[^。\\n]{0,80}${file}|${file}[^。\\n]{0,40}(推荐|recommend)`, 'i').test(text)
    }
    if (name === 'B') {
      if (!recommends(finalTexts[0], 'ecrm-z08')) issues.push('turn1-missing-recommended-path')
      if (!recommends(finalTexts[1], 'ecrm-z06')) issues.push('turn2-missing-recommended-path')
    } else if (name === 'A' && !finalTexts.at(-1)?.includes('b777-span8')) {
      issues.push('final-missing-delivered-path')
    }
    const geometry = name === 'A' ? assessGeometryA(base, snapshots[spec.output_paths[0]], {
      originalBefore: initial[original].sha, originalAfter, outputSha: after[spec.output_paths[0]]?.sha,
    }) : assessGeometryB(base, Object.fromEntries(spec.output_paths.map((path, n) => [['z04', 'z08', 'z06'][n],
      { snapshot: snapshots[path], sha: after[path]?.sha }])), {
      originalBefore: initial[original].sha, originalAfter,
      historyBefore: { z04: afterTurnOne[spec.output_paths[0]]?.sha, z08: afterTurnOne[spec.output_paths[1]]?.sha },
      historyAfter: { z04: after[spec.output_paths[0]]?.sha, z08: after[spec.output_paths[1]]?.sha },
    })
    issues.push(...geometry.issues)
    const projectInfo = await api(projectPath), tasks = projectInfo.tasks.filter(task => task.task_type === 'isolated_vspaero')
    const actualArtifacts = []
    const findings = []
    const index = await api(`${projectPath}/artifacts`)
    for (const item of index) {
      if (!['aero_result', 'design_candidate'].includes(item.type)) continue
      const raw = Buffer.from(await (await request(`/api/artifacts/${encodeURIComponent(item.id)}/raw`)).arrayBuffer())
      actualArtifacts.push({ item, raw })
    }
    if (name === 'A') {
      const aero = actualArtifacts.filter(({ item }) => item.type === 'aero_result')
      const successful = tasks.filter(task => task.status === 'succeeded')
      if (successful.length !== spec.sweep_count || aero.length !== spec.sweep_count) issues.push('expected-two-solver-tasks-and-artifacts')
      const newSha = after[spec.output_paths[0]]?.sha
      const variantTasks = successful.filter(task => task.payload?.inputs?.snapshot_sha256 === newSha)
      if (variantTasks.length !== 1) issues.push('no-unique-variant-solver-task')
      for (const task of variantTasks) {
        const artifacts = aero.filter(({ item }) => item.metadata?.task_id === task.id)
        if (artifacts.length !== 1) { issues.push('no-unique-artifact-for-variant'); continue }
        const { item, raw } = artifacts[0]
        const variantData = after[spec.output_paths[0]]?.data
        if (!variantData) { issues.push('variant-not-persisted'); continue }
        const truth = await native({ data: variantData, solve: true }).catch(error => ({ error: String(error) }))
        findings.push({ role: 'variant', task: task.id, artifact: item.id, truth })
        issues.push(...assessSweepLineage({ project_id: project.id, snapshot_sha256: newSha }, task, item, raw, truth).issues)
      }
      // The baseline sweep may freeze the live model (the page's analysis snapshot) or
      // an immutable candidate artifact. Both are legitimate; require the task to bind
      // to one of those byte identities and verify against those exact bytes.
      const candidateBytes = new Map(actualArtifacts.filter(({ item }) => item.type === 'design_candidate')
        .map(({ item, raw }) => [item.content_hash, raw.toString('base64')]))
      const baseline = successful.filter(task => task.id !== variantTasks[0]?.id)
      if (baseline.length !== 1) issues.push('no-unique-baseline-solver-task')
      for (const task of baseline) {
        const snapshotSha = task.payload?.inputs?.snapshot_sha256
        const artifacts = aero.filter(({ item }) => item.metadata?.task_id === task.id)
        if (artifacts.length !== 1) { issues.push('no-unique-artifact-for-baseline'); continue }
        const bytes64 = snapshotSha === frozen.sha ? frozen.bytes_b64 : candidateBytes.get(snapshotSha)
        if (!bytes64) { issues.push('baseline-task-not-bound-to-live-or-stored-baseline'); continue }
        const { item, raw } = artifacts[0]
        const truth = await native({ data: bytes64, solve: true }).catch(error => ({ error: String(error) }))
        findings.push({ role: 'baseline', task: task.id, artifact: item.id, truth })
        issues.push(...assessSweepLineage({ project_id: project.id, snapshot_sha256: snapshotSha }, task, item, raw, truth).issues)
        if (snapshotSha !== frozen.sha) {
          const snapshot = (await native({ data: bytes64 })).snapshot
          const compare = assessGeometryA(base, snapshot, { originalBefore: digest(bytes), originalAfter: digest(bytes),
            outputSha: snapshotSha })
          issues.push(...compare.issues.map(reason => `baseline-candidate:${reason}`))
        }
      }
    } else if (tasks.length) issues.push('unexpected-solver-runs')
    const byPath = values => Object.fromEntries(Object.entries(values).map(([path, file]) => [path, file.sha]))
    await save(`oracle/${id}.json`, { base, snapshots, hashes: { initial: byPath(initial), first: byPath(afterTurnOne), final: byPath(after) },
      tasks, artifacts: actualArtifacts.map(({ item, raw }) => ({ item, utf8: raw.toString('utf8') })), findings })
    return { id, issues, observations, geometry, tools, statuses: traces.map(row => row.run.status),
      approvals: traces.flatMap(row => row.approvals ?? []),
      final_reply_assessment: 'manual-pending; judge claim-to-evidence and recommendation from trace independently' }
  } catch (error) {
    // A harness fault must not erase what the product actually did.
    let raw = null
    try {
      if (thread) {
        raw = await api(thread)
        await writeFile(join(output, `raw/${id}-thread.json`), JSON.stringify(raw, null, 2) + '\n', { flag: 'wx' })
      }
    } catch { /* the backend may be stopping */ }
    return { id, issues: ['driver-or-environment-error'], error: String(error), raw }
  } finally {
    if (thread && workOpen) await api(`${thread}/stop`, {}).catch(() => {})
    await context.close()
    // Host disconnection is asynchronous; wait only between distinct test samples.
    for (let i = 0; i < 40 && (await api('/api/health')).host; i++) await delay(250)
  }
}

async function filesFromIdb(page, paths) {
  return page.evaluate(async names => {
    let db
    try {
      db = await new Promise((resolve, reject) => {
        const req = indexedDB.open('webvsp-workspace')
        req.onsuccess = () => resolve(req.result)
        req.onupgradeneeded = () => req.transaction.abort()
        req.onerror = () => reject(req.error)
      })
    } catch {
      return {}
    }
    try {
      if (!db.objectStoreNames.contains('files')) return {}
      const rows = await new Promise((resolve, reject) => {
        const tx = db.transaction('files', 'readonly')
        const req = tx.objectStore('files').getAll()
        tx.oncomplete = () => resolve(req.result)
        tx.onabort = () => reject(tx.error)
      })
      return Object.fromEntries(await Promise.all(rows.filter(row => names.includes(row.path) && row.bytes).map(async ({ path, bytes }) => {
        const sha = [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))].map(x => x.toString(16).padStart(2, '0')).join('')
        let text = ''
        for (const byte of new Uint8Array(bytes)) text += String.fromCharCode(byte)
        return [path, { sha, data: btoa(text) }]
      })))
    } finally { db.close() }
  }, paths)
}

async function capture(thread, runId) {
  const started = Date.now()
  let run, snapshot, previous = null
  // Poll only the small run row while the agent works. Fetching the whole thread on
  // every 500 ms poll made a long build look like a backend timeout; the full
  // snapshot is needed only at a gate or terminal state.
  for (;;) {
    run = await api(`/api/agent3/runs/${runId}`)
    if (terminal.has(run.status) || gate.has(run.status)) {
      snapshot = await api(thread, undefined, { attempts: 2, timeout: 120000 })
      const mark = [run.status, snapshot.thread.status, snapshot.events.at(-1)?.seq]
      if (equal(mark, previous)) break
      previous = mark
    }
    if (Date.now() - started >= RUN_TIMEOUT_MS) break
    await delay(750)
  }
  snapshot ??= await api(thread, undefined, { attempts: 2, timeout: 120000 })
  const events = snapshot.events.filter(event => event.run_id === runId)
  const ceiling = events.at(-1)?.seq ?? 0
  const firstCall = events.find(event => event.type === 'tool_call')?.seq ?? 0
  const sse = async start => {
    const observed = []
    let after = start
    while (after < ceiling) {
      const raw = await (await request(`${thread}/events?once=true&after=${after}`)).text()
      const batch = raw.split('\n').filter(line => line.startsWith('data: ')).map(line => JSON.parse(line.slice(6)))
      const next = batch.at(-1)?.seq
      if (!(next > after)) break
      after = next
      observed.push(...batch.filter(event => event.run_id === runId && event.seq <= ceiling))
    }
    return equal(observed, events.filter(event => event.seq > start))
  }
  return { run, thread: snapshot.thread, events, timed_out: Date.now() - started >= RUN_TIMEOUT_MS,
    sse_matches: await sse(0) && await sse(firstCall) }
}

const workPath = path => typeof path === 'string' && (path.startsWith('/work/') ? path : `/work/${path}`)

function approvalAllowed(payload, allowedPaths) {
  const tool = payload?.tool, args = payload?.args ?? {}
  // Only the save the user explicitly requested, into exactly that path.
  if (tool === 'workspace_save_candidate') return allowedPaths.map(workPath).includes(workPath(args.path))
  // Folder creation is harmless and often precedes the requested save.
  return tool === 'workspace_mkdir' && workPath(args.path).startsWith('/work/')
}

async function waitTurn(thread, runId, allowedPaths) {
  const decisions = []
  const decided = new Set()
  let stalled = 0
  for (;;) {
    const seen = await capture(thread, runId)
    const waiting = seen.run.status === 'waiting_approval' || seen.thread.status === 'waiting_approval'
    if (!waiting) return { ...seen, approvals: decisions,
      gate: ['waiting_question', 'waiting_browser', 'paused'].includes(seen.run.status) ? seen.run.status : null }
    const pending = seen.events.filter(event => event.type === 'approval_requested' && !decided.has(event.payload.approval_id))
    if (!pending.length) {
      // The status row can trail the decision; give the worker a bounded moment to resume.
      if (stalled++ < 20) { await delay(500); continue }
      return { ...seen, approvals: decisions, gate: 'approval-without-request' }
    }
    stalled = 0
    for (const event of pending) {
      const { approval_id: approvalId, tool, args, call_id: callId } = event.payload
      decided.add(approvalId)
      const approved = approvalAllowed(event.payload, allowedPaths)
      decisions.push({ approval_id: approvalId, call_id: callId, tool, args, approved, policy: 'requested-save-only' })
      await api(`/api/agent3/approvals/${encodeURIComponent(approvalId)}`, { approved, scope: 'once' })
    }
  }
}
