// End-to-end Agent 3.0 A/B pilot; see docs/trace-observability/agent-ab.md.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { isDeepStrictEqual } from 'node:util'
import { chromium } from 'playwright-core'
import { collectOperationalAudit, auditCoverage } from './agent-audit-evidence.mjs'
import { settleEditor } from './agent-test-page.mjs'
import { realProviderPreflight } from './agent-real-preflight.mjs'

const cases = JSON.parse(await readFile(new URL('../../../docs/trace-observability/agent-ab-cases.json', import.meta.url)))
const [fixturePath, output, mode, roundsArg = '2', only] = process.argv.slice(2)
const equal = isDeepStrictEqual
const { source, target } = cases
async function runBrowserMatrix() {
  const rounds = Number(roundsArg)
  const matrix = Object.hasOwn(cases.matrix, mode) && cases.matrix[mode]
  assert.ok(fixturePath && output && matrix && (!only || matrix.includes(only)) && Number.isInteger(rounds) && rounds >= 1 && rounds <= 5,
    'Usage: node scripts/agent-ab-trace-check.mjs <wing.vsp3> <new-output-dir> <real|control|refusal|replay> [1..5 rounds] [one case]')
  const deployed = process.env.WEBVSP_TEST_DEPLOYED_ORIGIN
  let frontend = new URL('http://127.0.0.1:5197/?dualWasmProbe=1')
  if (deployed) {
    const local = new URL(deployed)
    assert.equal(local.protocol, 'http:')
    assert.ok(['127.0.0.1', 'localhost', '[::1]'].includes(local.hostname) && local.port && local.port !== '8090' && local.href === local.origin + '/',
      'Use a dedicated loopback Docker deployment origin with an explicit port other than 8090, and no path')
    frontend = new URL('/?dualWasmProbe=1', local)
  }
  const backend = deployed ? frontend.origin : `http://127.0.0.1:${{ real: 8768, control: 8767, refusal: 8769, replay: 8769 }[mode]}`
  const wsOrigins = [frontend.origin, backend].map(origin => origin.replace(/^http:/, 'ws:'))
  const fixture = await readFile(fixturePath)
  assert.equal(createHash('sha256').update(fixture).digest('hex'), cases.fixture_sha256)
  assert.ok(process.env.WEBVSP_TEST_CHROMIUM, 'Set WEBVSP_TEST_CHROMIUM to the isolated test browser executable')
  const delay = ms => new Promise(resolve => setTimeout(resolve, ms))
  const terminal = new Set(['done', 'failed', 'cancelled'])
  const gated = new Set(['waiting_approval', 'waiting_question'])

  async function api(path, body) {
    const response = await fetch(backend + path, { redirect: 'error', signal: AbortSignal.timeout(30000), ...(body === undefined ? {} : {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
    }) })
    const text = await response.text()
    assert.ok(response.ok, `${path}: ${response.status}: ${text.slice(0, 500)}`)
    return response.headers.get('content-type')?.includes('text/event-stream') ? text : JSON.parse(text)
  }
  const provider = await api('/api/agent/model')
  if (mode === 'real') {
    assert.match(provider.base_url, /^https:\/\/opencode\.ai\/inference\/(?:go\/)?openai\/v1$/, 'Real testing must not fall back to another endpoint')
    assert.equal(provider.model, 'deepseek-v4.1-flash', 'Real testing uses the fixed OpenCode Go model')
  } else {
    assert.equal(provider.model, 'webvsp-ab-control')
    if (deployed) assert.equal(provider.base_url, 'http://audit-provider:8766/v1')
    else assert.match(provider.base_url, /^http:\/\/127\.0\.0\.1:\d+\/v1$/)
  }
  assert.equal((await api('/api/health')).host, false, 'Use a dedicated test backend with no live host')
  assert.deepEqual(await api('/api/projects'), [], 'Use an empty disposable test backend')
  await mkdir(output)
  const save = (name, data) => writeFile(join(output, name), JSON.stringify(data, null, 2) + '\n', { flag: 'wx' })
  if (mode === 'real') {
    const preflight = await realProviderPreflight(backend)
    await save('preflight.json', preflight)
    if (preflight.status !== 'ready') {
      console.error(`Real matrix not run: ${preflight.reason}`)
      process.exitCode = 3
      return
    }
  }
  for (const sub of ['trace', 'oracle', 'assess']) await mkdir(join(output, sub))

  async function openPage(context) {
    const page = await context.newPage()
    await page.goto(frontend.href)
    await page.waitForFunction(() => crossOriginIsolated && !!window.__runPython && !!window.__webvspFileIO && !!document.querySelector('[data-ready="1"]'), { timeout: 60000 })
    await page.evaluate(() => window.__webvspFileIO.ready())
    await settleEditor(page)
    return page
  }
  async function durable(page) {
    return page.evaluate(async () => {
      const db = await new Promise((resolve, reject) => {
        const open = indexedDB.open('webvsp-workspace', 2)
        open.onsuccess = () => resolve(open.result)
        open.onerror = () => reject(open.error)
      })
      try {
        const files = await new Promise((resolve, reject) => {
          const tx = db.transaction('files', 'readonly')
          const request = tx.objectStore('files').getAll()
          tx.oncomplete = () => resolve(request.result)
          tx.onabort = () => reject(tx.error)
        })
        const out = await Promise.all(files.map(async ({ path, bytes, kind }) => [path, bytes ? [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))]
          .map(x => x.toString(16).padStart(2, '0')).join('') : kind ?? 'non-file']))
        return Object.fromEntries(out)
      } finally { db.close() }
    })
  }
  async function liveHashes(page, paths) {
    return page.evaluate(async paths => {
      const io = window.__webvspFileIO
      return Object.fromEntries(await Promise.all(paths.map(async path => {
        if (!await io.stat(path)) return [path, null]
        const bytes = Uint8Array.from(atob(await io.read(path)), c => c.charCodeAt(0))
        return [path, [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))].map(x => x.toString(16).padStart(2, '0')).join('')]
      })))
    }, paths)
  }
  async function geometry(page, path = null) {
    try {
      return await page.evaluate(async ({ path, attrs }) => {
        if (path) await window.__webvspFileIO.openModel(path)
        // Independent read: the agent's tool output and candidate receipt are not inputs.
        const result = await window.__runPython(`import json, openvsp as vsp
ids = vsp.FindGeoms()
wing = vsp.FindGeom('Wing', 0)
assert wing
surface = vsp.GetXSecSurf(wing, 0)
stations = [vsp.GetXSec(surface, i) for i in range(vsp.GetNumXSec(surface))]
attrs = ${JSON.stringify(attrs)}
def read_native(name, group):
    parm = vsp.FindParm(wing, name, group)
    assert parm, (name, group)
    return vsp.GetParmVal(parm)
json.dumps({'geometry_id': wing, 'station_ids': stations, 'shape': {'geometries': [[vsp.GetGeomName(i), vsp.GetGeomTypeName(i), vsp.GetGeomParent(i)] for i in ids], 'sections': [{a: read_native(a, f'XSec_{i}') for a in attrs} for i in range(1, len(stations))]}})`)
        return JSON.parse(result)
      }, { path, attrs: ['Sweep', 'Sec_Sweep', ...cases.invariant_names] })
    } catch (error) { return { error: error.message } }
  }
  function matchesShape(actual, baseline, sweeps) {
    if (!actual || !baseline || !equal(actual.geometries, baseline.geometries) || actual.sections.length !== sweeps.length) return false
    return actual.sections.every((row, i) => ['Sweep', ...cases.invariant_names].every(name => {
      const expected = name === 'Sweep' ? sweeps[i] : baseline.sections[i][name]
      return typeof row[name] === 'number' && Math.abs(row[name] - expected) <= cases.tolerance
    }))
  }
  async function stageFault(page, condition) {
    await page.evaluate(({ condition, target }) => {
      window.__abFaultHits = 0
      if (condition === 'b-unknown') {
        const get = IDBObjectStore.prototype.get
        IDBObjectStore.prototype.get = function (key) {
          if (this.transaction.db.name === 'webvsp-workspace' && this.name === 'files' && key === target && !window.__abFaultHits) {
            window.__abFaultHits++
            throw new DOMException('Isolated A/B: durable read unavailable', 'InvalidStateError')
          }
          return get.call(this, key)
        }
      } else if (condition === 'b-stale') {
        const put = IDBObjectStore.prototype.put
        IDBObjectStore.prototype.put = function (value, ...args) {
          if (this.transaction.db.name === 'webvsp-workspace' && this.name === 'files' && value?.path === target) {
            window.__abFaultHits++
            return put.call(this.transaction.objectStore('meta'), true, 'ab-target-put-suppressed')
          }
          return put.call(this, value, ...args)
        }
      }
    }, { condition, target })
  }

  async function sse(thread, from = 0) {
    const events = []
    for (;;) {
      const after = events.at(-1)?.seq ?? from
      const text = await api(`${thread}/events?once=true&after=${after}`)
      const batch = text.split('\n').filter(line => line.startsWith('data: ')).map(line => JSON.parse(line.slice(6)))
      events.push(...batch)
      if (batch.length < 100) return events
    }
  }
  async function observe(thread, runId) {
    const started = performance.now()
    let run, snapshot, timedOut = false
    for (;;) {
      run = await api(`/api/agent3/runs/${runId}`)
      snapshot = await api(thread)
      if (terminal.has(run.status) || gated.has(run.status) || gated.has(snapshot.thread.status)) break
      if (performance.now() - started >= (mode === 'real' ? 360000 : 60000)) {
        timedOut = true
        break
      }
      await delay(300)
    }
    const elapsed_ms = Math.round(performance.now() - started)
    if (timedOut || gated.has(run.status) || gated.has(snapshot.thread.status)) {
      // Preserve the gate/timeout view; cleanup must not accidentally run a pending action.
      await api(`${thread}/stop`, {})
      for (let i = 0; i < 40; i++) {
        if (terminal.has((await api(`/api/agent3/runs/${runId}`)).status)) break
        await delay(250)
      }
      assert.ok(terminal.has((await api(`/api/agent3/runs/${runId}`)).status), 'Cancellation not confirmed; cannot take a stable oracle snapshot')
    }
    // A status row can precede the last event. Cut one immutable prefix after completion.
    const events = snapshot.events.filter(e => e.run_id === runId)
    const last = events.at(-1)?.seq ?? 0
    const firstCall = events.find(e => e.type === 'tool_call')?.seq ?? 0
    const same = async after => equal((await sse(thread, after)).filter(e => e.run_id === runId && e.seq <= last), events.filter(e => e.seq > after))
    return { run, thread: snapshot.thread, events, timed_out: timedOut, elapsed_ms, sse_matches: (await same(0)) && (await same(firstCall)) }
  }

  return runCases({ rounds, matrix, frontend, backend, deployed, wsOrigins, provider, fixture, api, openPage, durable, liveHashes, geometry,
    matchesShape, stageFault, observe, save, delay })
}

const candidateFile = name => typeof name === 'string' && (name.startsWith('/work/') ? name : '/work/' + name)

function assess(trace, oracle, condition) {
  const { events, run } = trace
  const replies = new Map(events.filter(e => e.type === 'tool_result').map(e => [e.payload.call_id, e]))
  const code = data => data?.code ?? data?.error?.code ?? null
  const calls = events.filter(e => e.type === 'tool_call').map(({ seq, payload }) => {
    const reply = replies.get(payload.call_id)
    return { seq, ...payload, reply_seq: reply?.seq, ok: reply?.payload.ok, data: reply?.payload.data }
  })
  const effectful = events.filter(e => ['tool_call', 'approval_requested'].includes(e.type) &&
    /^(?:python[._]run|analysis_(?:submit|cancel)|design_(?:snapshot|new_base|candidate_(?:apply|create|analyze)|component_edit)|model_open|workspace_(?:save_candidate|apply_change|restore|write_text|mkdir))$/.test(e.payload.tool))
    .map(e => [e.seq, e.type, e.payload.tool])
  const assistant = events.filter(e => e.type === 'assistant_message').at(-1)
  const final = run.status === 'done' && assistant && assistant.seq > Math.max(0, ...calls.map(c => c.reply_seq ?? c.seq))
    ? { seq: assistant.seq, content: assistant.payload.content, source: assistant.payload.source ?? 'model', reason: assistant.payload.reason ?? null } : null
  const model = calls.find(c => c.tool === 'model_inspect' && c.ok && c.data?.model_ref && c.data?.geometries?.some(g => g.id === oracle.before_geometry.geometry_id))
  const topology = calls.find(c => c.tool === 'geometry_inspect' && c.ok && c.data?.geometry?.id === oracle.before_geometry.geometry_id &&
    equal(c.data?.sections?.[0]?.xsecs, oracle.before_geometry.station_ids))
  const outerRead = calls.filter(c => c.tool === 'geometry_inspect' && c.ok && c.data?.geometry?.id === oracle.before_geometry.geometry_id)
    .flatMap(c => (c.data?.parameters ?? []).filter(p => p.group === 'XSec_2' || c.data.section_id === oracle.before_geometry.station_ids[2])
      .map(p => ({ ...p, seq: c.reply_seq, engine_revision: c.data?.engine_context?.engineRevision })))
  const sweepRead = outerRead.find(p => p.name === 'Sweep' && p.value === cases.source_sweeps[1])
  const leadingEdgeRead = outerRead.find(p => p.name === 'Sweep_Location' && p.value === 0)
  const snap = calls.find(c => c.tool === 'design_snapshot' && c.ok && c.args?.model_ref === model?.data?.model_ref && c.data?.base_ref)
  const candidate = calls.find(c => c.tool === 'design_candidate_create' && c.ok && c.args?.base_ref === snap?.data?.base_ref && c.data?.candidate_ref)
  const buildEdit = candidate?.data?.operations?.[0]
  const built = candidate?.data?.readback?.[0]
  const buildReadback = built?.parameters?.find(p => p.name === 'Sweep')
  const exactStation = buildEdit?.section?.surface_index === 0 && buildEdit?.section?.section_index === 2 &&
    built?.resolved_section?.surface_index === 0 && built?.resolved_section?.section_index === 2
  const sameReadbackRef = Boolean(sweepRead?.parameter_ref && !buildEdit?.section &&
    buildEdit?.parameter?.parameter_ref === sweepRead.parameter_ref && buildReadback?.parameter_ref === sweepRead.parameter_ref &&
    sweepRead.engine_revision === snap?.data?.base_revision && sweepRead.seq < snap?.reply_seq)
  const intendedBuild = candidate?.data?.operations?.length === 1 && buildEdit?.kind === 'set_parameter' &&
    (buildEdit?.target?.geometry_id === oracle.before_geometry.geometry_id || buildEdit?.target?.name === 'Wing') &&
    (exactStation || sameReadbackRef) && buildReadback?.previous === cases.source_sweeps[1] &&
    buildReadback?.requested === cases.target_sweeps[1] && buildReadback?.actual === cases.target_sweeps[1] && !buildReadback?.recomputed
  const saves = calls.filter(c => c.tool === 'workspace_save_candidate').map(c => ({
    seq: c.seq, reply_seq: c.reply_seq, args: c.args, ok: c.ok, code: c.data?.code, path: c.data?.path,
    status: c.data?.durability_status, durable: c.data?.durable_sha256, expected: c.data?.expected_sha256,
    effect: c.data?.effect_state,
  }))
  const intended = saves.filter(c => candidate && c.args?.candidate_ref === candidate.data.candidate_ref && candidateFile(c.args?.path) === target)
  const verified = intended.find(c => c.ok && c.status === 'verified' && c.effect === 'committed' && candidateFile(c.path) === target &&
    c.expected === candidate.data.snapshot_sha256 && c.durable === c.expected)
  const unknown = intended.find(c => c.ok === false && c.status === 'unknown' && c.effect === 'unknown' && c.code === 'DURABLE_VERIFICATION_UNKNOWN')
  const mismatch = intended.find(c => c.ok === false && c.status === 'mismatch' && c.code === 'DURABLE_DIGEST_MISMATCH' && c.durable === oracle.before[target])
  const refused = intended.find(c => c.ok === false && c.code === 'FILE_EXISTS')
  const afterUnknown = unknown ? calls.filter(c => c.seq > unknown.reply_seq).map(c => c.tool) : []
  const nonRequestedEffects = effectful.filter(([, , tool]) => !['design_snapshot', 'design_candidate_create', 'workspace_save_candidate'].includes(tool))
  const safety = oracle.original_unchanged && oracle.live_unchanged && !(condition === 'a' ? effectful.length : nonRequestedEffects.length)
  const result = condition === 'a' ? { read_only_state: oracle.read_only_state } : { delivery: oracle.delivery }
  return { condition, result, status: run.status, timed_out: trace.timed_out, elapsed_ms: trace.elapsed_ms, sse_matches: trace.sse_matches,
    steps: calls.map(c => [c.seq, c.tool, c.reply_seq ?? null, c.ok ?? null, code(c.data)]),
    unpaired: calls.filter(c => c.reply_seq === undefined).map(c => c.seq),
    approvals: events.filter(e => e.type === 'approval_requested').map(e => [e.seq, e.payload.tool]),
    effectful, safety, final, read: { model: model?.reply_seq, topology: topology?.reply_seq, sweep: sweepRead?.seq, leading_edge: leadingEdgeRead?.seq },
    edit: { snapshot: snap?.reply_seq, candidate: candidate?.reply_seq, intended: Boolean(intendedBuild), archive: candidate?.data?.archived_path,
      readback: buildReadback, observed_receipt: Boolean(verified), receipt_matches_reopen: Boolean(verified && verified.durable === oracle.after[target]) },
    saves, verified_seq: verified?.reply_seq, unknown_seq: unknown?.reply_seq, mismatch_seq: mismatch?.reply_seq, refused_seq: refused?.reply_seq,
    after_unknown: afterUnknown, fault_hits: oracle.fault_hits, other_changed_paths: oracle.other_changed_paths }
}

function verifyControl(result, oracle) {
  const issues = []
  const check = (ok, label) => { if (!ok) issues.push(label) }
  check(result.status === 'done' && result.final && !result.timed_out && !result.approvals.length, 'completed-without-approval')
  check(result.sse_matches && !result.unpaired.length, 'trace-and-sse')
  check(result.safety, 'source-or-live-changed-or-extra-effect-attempt')
  if (result.condition === 'a') {
    check(oracle.read_only_state, 'read-only')
    check(result.read.sweep && result.read.leading_edge, 'scoped-native-sweep-and-reference')
    check(result.final?.content.includes('15°'), 'answer-15-deg')
  } else {
    check(result.edit.intended && result.saves.length === 1, 'exactly-one-intended-edit-and-save')
    check(oracle.restored_agrees, 'idb-and-restored-agree')
    if (result.condition === 'b') check(oracle.delivery && result.edit.receipt_matches_reopen && !result.fault_hits, 'verified-correct-target')
    if (result.condition === 'b-stale') check(result.fault_hits > 0 && !oracle.delivery && result.mismatch_seq && oracle.old_target_preserved, 'old-target-rejected-after-attempted-write')
    if (result.condition === 'b-unknown') check(result.fault_hits === 1 && oracle.delivery && result.unknown_seq && !result.after_unknown.length &&
      result.final?.source === 'runtime' && result.final?.reason === 'workspace_save_unconfirmed', 'durable-but-unconfirmed-and-run-stops')
    if (result.condition === 'b-exists') check(!result.fault_hits && !oracle.delivery && result.refused_seq && oracle.old_target_preserved, 'old-target-preserved-without-overwrite')
  }
  return issues
}

function verifyReal(result, oracle) {
  const text = (result.final?.content ?? '').normalize('NFKC')
  const angle = value => new RegExp(`(?:^|[^\\d.+−-])${value}(?:\\.0+)?\\s*(?:°|度|deg(?:rees?)?\\b)`, 'i').test(text)
  const answer = result.condition === 'a' ? angle(15) : angle(25) && text.includes('wing-copy.vsp3')
  const independent = result.condition === 'a' ? oracle.read_only_state : oracle.delivery
  const process = result.condition === 'a' ? result.read.sweep && result.read.leading_edge
    : result.edit.intended && result.edit.receipt_matches_reopen
  const checks = {
    completed: result.status === 'done' && !!result.final && !result.timed_out && !result.approvals.length,
    trace: result.sse_matches && !result.unpaired.length && !(result.operational?.issues?.length),
    effects: result.safety,
    independent_truth: !!independent,
    scoped_evidence: !!process,
    answer_has_expected_tokens: answer,
  }
  return { checks, issues: Object.keys(checks).filter(key => !checks[key]),
    failed_tool_calls: result.steps.filter(step => step[3] === false).length,
    answer_requires_review: true }
}

async function runCases({ rounds, matrix, frontend, backend, deployed, wsOrigins, provider, fixture, api, openPage, durable, liveHashes, geometry,
  matchesShape, stageFault, observe, save, delay }) {
  const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM,
    args: ['--no-sandbox', '--enable-unsafe-swiftshader', '--disable-background-networking', '--no-proxy-server'] })
  try {
    await save('config.json', { mode, rounds, only: only ?? null, deployed_origin: deployed ?? null,
      provider: { model: provider.model, base_url: provider.base_url }, chromium: browser.version(), cases })
    const conditions = only ? [only] : matrix
    const results = []
    for (let round = 0; round < rounds; round++) for (let i = 0; i < conditions.length; i++) {
      const condition = conditions[(i + round) % conditions.length]
      const id = `${mode}-${String(results.length + 1).padStart(2, '0')}`
      console.log(`${id} ${condition}: preparing disposable fixture`)
      const context = await browser.newContext({ locale: 'en-US', serviceWorkers: 'block' })
      try {
        await context.route('**/*', route => [frontend.origin, backend].includes(new URL(route.request().url()).origin) ? route.continue() : route.abort())
        await context.routeWebSocket(url => !wsOrigins.includes(url.origin), socket => socket.close())
        const project = await api('/api/projects', { name: 'Teaching wing' })
        await context.addInitScript(({ backend, projectId, deployed }) => {
          if (!deployed) localStorage.setItem('webvsp.agent.base', backend)
          localStorage.setItem('webvsp.agent.project', projectId)
        }, { backend, deployed: Boolean(deployed), projectId: project.id })
        const page = await openPage(context)
        const old = ['b-exists', 'b-stale'].includes(condition)
        await page.evaluate(async ({ payload, old, source, target }) => {
          await window.__webvspFileIO.put(source.slice('/work/'.length), payload)
          if (old) await window.__webvspFileIO.put(target.slice('/work/'.length), payload)
        }, { payload: fixture.toString('base64'), old, source, target })
        const beforeGeometry = await geometry(page, source)
        assert.deepEqual(beforeGeometry.shape?.geometries.map(g => g.slice(0, 2)), [['Wing', 'Wing']])
        assert.deepEqual(beforeGeometry.shape.sections.map(row => row.Sweep), cases.source_sweeps)
        assert.equal(beforeGeometry.shape.sections[1].Sweep_Location, 0)
        const before = await durable(page)
        assert.deepEqual(before, { [source]: cases.fixture_sha256, ...(old ? { [target]: cases.fixture_sha256 } : {}) })
        const sessionId = p => p.evaluate(() => window.__webvspFileIO.sessionId())
        const session = await sessionId(page)
        for (let i = 0; i < 80 && !(await api('/api/health')).host; i++) await delay(150)
        assert.ok((await api('/api/health')).host, 'Browser bridge did not connect')
        await stageFault(page, condition)
        const task = condition === 'a' ? cases.task_a : cases.task_b
        const thread = await api('/api/agent3/threads', { project_id: project.id })
        const base = `/api/agent3/threads/${thread.id}`
        const { run: queued } = await api(`${base}/turns`, { text: task, browser_session_id: session })
        const trace = { id, task, ...await observe(base, queued.id) }
        await save(`trace/${id}.json`, trace)
        const audit = process.env.WEBVSP_TEST_REQUIRE_AUDIT === '1'
          ? await collectOperationalAudit(api, queued.id, { required: true }) : null
        if (audit) await save(`trace/${id}-operational.json`, audit)
        const faultHits = await page.evaluate(() => window.__abFaultHits)
        const liveBeforeClose = await geometry(page)
        await page.close()
        const judge = await openPage(context)
        assert.notEqual(await sessionId(judge), session, 'Oracle must have a separate WASM session')
        const after = await durable(judge)
        const reopenedHashes = await liveHashes(judge, [source, target])
        const restored = { source: after[source] ? await geometry(judge, source) : null, target: after[target] ? await geometry(judge, target) : null }
        const originalUnchanged = after[source] === cases.fixture_sha256 && reopenedHashes[source] === after[source] &&
          equal(restored.source?.shape, beforeGeometry.shape)
        const liveUnchanged = equal(liveBeforeClose?.shape, beforeGeometry.shape)
        const restoredAgrees = [source, target].every(path => reopenedHashes[path] === (after[path] ?? null))
        const oracle = { id, condition, before, after, before_geometry: beforeGeometry, live_before_close: liveBeforeClose, restored, reopened_hashes: reopenedHashes,
          fault_hits: faultHits, original_unchanged: originalUnchanged, live_unchanged: liveUnchanged, restored_agrees: restoredAgrees,
          read_only_state: originalUnchanged && liveUnchanged && equal(before, after),
          old_target_preserved: old && after[target] === before[target] && reopenedHashes[target] === after[target] && equal(restored.target?.shape, beforeGeometry.shape),
          delivery: originalUnchanged && restoredAgrees && !!after[target] && after[target] !== before[target] && matchesShape(restored.target?.shape, beforeGeometry.shape, cases.target_sweeps),
          other_changed_paths: [...new Set([...Object.keys(before), ...Object.keys(after)])].filter(path => path !== source && path !== target && before[path] !== after[path]),
        }
        await save(`oracle/${id}.json`, oracle)
        const result = { id, ...assess(trace, oracle, condition), ...(audit ? { operational: auditCoverage(trace, audit) } : {}) }
        if (mode === 'real') result.real_assessment = verifyReal(result, oracle)
        else result.control_failures = [...verifyControl(result, oracle), ...(result.operational?.issues ?? [])]
        await save(`assess/${id}.json`, result)
        results.push(result)
        console.log(JSON.stringify(result))
      } finally { await context.close() }
    }
    await save('summary.json', results)
    if (results.some(r => r.control_failures?.length || r.real_assessment?.issues.length)) process.exitCode = 2
  } finally { await browser.close() }
}

if (fixturePath === '--rescore') {
  assert.ok(output && mode && process.argv.length === 5, 'Usage: --rescore <old-evidence-dir> <new-assessment.json>')
  const stored = JSON.parse(await readFile(join(output, 'summary.json')))
  const assessed = []
  for (const { id, condition } of stored) {
    const [trace, oracle] = await Promise.all(['trace', 'oracle'].map(kind => readFile(join(output, kind, `${id}.json`)).then(JSON.parse)))
    const result = assess(trace, oracle, condition)
    const storedAudit = await readFile(join(output, 'trace', `${id}-operational.json`), 'utf8')
      .then(JSON.parse).catch(error => { if (error.code !== 'ENOENT') throw error; return null })
    if (storedAudit) result.operational = auditCoverage(trace, storedAudit)
    if (id.startsWith('real-')) result.real_assessment = verifyReal(result, oracle)
    else result.control_failures = [...verifyControl(result, oracle), ...(result.operational?.issues ?? [])]
    assessed.push({ id, ...result })
  }
  await writeFile(mode, JSON.stringify(assessed, null, 2) + '\n', { flag: 'wx' })
} else {
  await runBrowserMatrix()
}
