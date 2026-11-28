// Case D: does an Agent-run isolated VSPAERO sweep really belong to the model the user
// has open, and does an identical request reuse that sweep instead of inventing one?
//
// The scripted provider only chooses the contract calls. Judge the tool results against
// persisted solver artifacts, and check source integrity in a fresh WASM session.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { basename, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { isDeepStrictEqual as equal } from 'node:util'
import { collectOperationalAudit, auditCoverage } from './agent-audit-evidence.mjs'
import { settleEditor } from './agent-test-page.mjs'

const cases = JSON.parse(await readFile(new URL('../../../docs/trace-observability/agent-cases-d.json', import.meta.url), 'utf8'))
const seedPath = fileURLToPath(new URL('../../../src/test/py/tests/wing.vsp3', import.meta.url))
const source = '/work/wing.vsp3'
const digest = bytes => createHash('sha256').update(bytes).digest('hex')
const delay = ms => new Promise(resolve => setTimeout(resolve, ms))
const terminal = new Set(['done', 'failed', 'cancelled'])
const gate = new Set(['waiting_question', 'waiting_browser', 'paused'])
const HEX64 = /^[a-f0-9]{64}$/
const HELP = 'Usage: agent-d-trace-check.mjs <new-output-dir> [1..3 rounds] | --rescore <existing-output-dir>'

function originFrom(raw) {
  const origin = new URL(raw)
  assert.ok(origin.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(origin.hostname) &&
    origin.port && origin.port !== '8090' && origin.href === origin.origin + '/' && !origin.username && !origin.password,
  'Use an explicit, dedicated loopback Docker HTTP origin, never port 8090')
  return origin.origin
}

function pairEvents(events) {
  const calls = new Map(), issues = []
  for (const event of events) {
    const payload = event.payload ?? {}
    if (event.type === 'tool_call') {
      if (!payload.call_id || calls.has(payload.call_id)) issues.push(`invalid-tool-call:${event.seq}`)
      else calls.set(payload.call_id, { ...payload, seq: event.seq })
    } else if (event.type === 'tool_result') {
      const call = calls.get(payload.call_id)
      if (!call || call.result || call.tool !== payload.tool) issues.push(`unmatched-tool-result:${event.seq}`)
      else call.result = { ...payload, seq: event.seq }
    }
  }
  return { calls: [...calls.values()], issues }
}

async function durableHashes(page) {
  return page.evaluate(async () => {
    const db = await new Promise((resolve, reject) => {
      const request = indexedDB.open('webvsp-workspace')
      request.onsuccess = () => resolve(request.result)
      request.onupgradeneeded = () => request.transaction.abort()
      request.onerror = () => reject(request.error)
    })
    try {
      const files = await new Promise((resolve, reject) => {
        const tx = db.transaction('files', 'readonly')
        const request = tx.objectStore('files').getAll()
        tx.oncomplete = () => resolve(request.result)
        tx.onabort = () => reject(tx.error ?? Error('Could not read workspace files'))
      })
      return Object.fromEntries(await Promise.all(files.map(async ({ path, bytes }) => [path,
        bytes == null ? null : Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
          b => b.toString(16).padStart(2, '0')).join('')])))
    } finally { db.close() }
  })
}

const finite = value => typeof value === 'number' && Number.isFinite(value)

function assess(trace, oracle, audit) {
  const issues = []
  const check = (ok, label) => { if (!ok) issues.push(label) }
  check(!trace.timed_out, 'run-timed-out')
  check(trace.sse_matches, 'sse-replay-mismatch')
  check(trace.run.status === 'done', `run-status:${trace.run.status}`)
  check(!trace.events.some(event => ['approval_requested', 'question_requested'].includes(event.type)),
    'unexpected-human-gate')
  const { calls, issues: pairing } = pairEvents(trace.events)
  check(!pairing.length, `event-pairing:${pairing.join(',')}`)
  const byName = name => calls.filter(call => call.tool === name)
  const inspect = byName('model_inspect')[0]
  const submits = byName('analysis_submit')
  const reads = byName('analysis_get_run')
  check(inspect?.result?.ok === true && typeof inspect?.result?.data?.model_ref === 'string', 'missing-model-inspect')
  check(submits.length === 3, `analysis-submit-count:${submits.length}`)
  check(reads.length >= 1, 'missing-analysis-read')
  const submit = submits[0]?.result?.data ?? {}
  const reuse = submits[1]?.result?.data ?? {}
  const changed = submits[2]?.result?.data ?? {}
  const readFor = id => reads.filter(call => call.args?.run_id === id).at(-1)?.result?.data ?? {}
  const read = readFor(submit.run_id), other = readFor(changed.run_id)
  check(calls.every(call => call.result?.ok === true && ['model_inspect', 'analysis_submit', 'analysis_get_run'].includes(call.tool)),
    'unexpected-or-failed-tool')
  check(submit.reused !== true && changed.reused !== true && typeof changed.run_id === 'string' && changed.run_id !== submit.run_id,
    'changed-grid-reused-stale-run')
  check(equal(changed.inputs?.conditions, cases.changed_conditions) &&
    changed.inputs?.snapshot_sha256 === submit.inputs?.snapshot_sha256 && other.run_id === changed.run_id &&
    other.run_status === 'succeeded' && other.source === cases.provenance &&
    equal(other.cl_by_alpha?.map(row => row.alpha), [-3, 0, 3]), 'changed-grid-does-not-have-own-result')
  const ids = [submit.run_id, changed.run_id].sort()
  check(equal(oracle.tasks.map(task => task.id).sort(), ids) && oracle.tasks.every(task => task.status === 'succeeded'),
    'task-store-does-not-contain-exactly-two-completed-jobs')
  check(oracle.artifacts.length === 2 && new Set(oracle.artifacts.map(item => item.id)).size === 2 &&
    new Set(oracle.artifacts.map(item => item.digest)).size === 2, 'expected-two-distinct-solver-artifacts')
  for (const [submission, reply] of [[submit, read], [changed, other]]) {
    const item = oracle.artifacts.find(item => item.task_id === submission.run_id)
    const task = oracle.tasks.find(item => item.id === submission.run_id)
    const record = item?.record
    check(item?.hash_verified && record?.provenance === cases.provenance && record?.solver?.exitCode === 0 &&
      HEX64.test(record.solver.meshSha256 ?? '') && equal(record.inputs, task?.payload?.inputs) &&
      equal(record.inputs, submission.inputs), 'artifact-provenance-mismatch')
    check(equal(record?.cases?.map(({ alpha, cl, cd, ld, residual, converged }) => ({ alpha, cl, cd, ld, residual, converged })),
      reply.cl_by_alpha) && Array.isArray(reply.cl_by_alpha), 'artifact-coefficients-do-not-match-tool-read')
  }
  check(submits[0]?.result?.ok === true && typeof submit.run_id === 'string', 'analysis-submit-failed')
  check(submit.inputs?.conditions && equal(submit.inputs.conditions, cases.conditions), 'submit-conditions-mismatch')
  check(submit.inputs?.model_ref === inspect?.result?.data?.model_ref, 'submit-model-ref-mismatch')
  check(HEX64.test(submit.inputs?.snapshot_sha256 ?? ''), 'submit-snapshot-digest-missing')
  check(basename(submit.inputs?.model_name ?? '') === basename(source), 'submit-model-name-mismatch')
  check(read.run_status === 'succeeded' && read.source === cases.provenance, `read-not-verified:${read.run_status}/${read.source}`)
  check(read.inputs?.provenance === cases.provenance, 'read-inputs-provenance-missing')
  check(read.inputs?.snapshot_sha256 === submit.inputs?.snapshot_sha256, 'read-snapshot-does-not-match-submit')
  const actual = read.inputs?.actual_solver_inputs
  const expect = cases.expect
  check(actual && ['MachStart', 'ReCref', 'GeomSet', 'ThinGeomSet', 'AlphaStart', 'AlphaNpts'].every(key => finite(actual[key])),
    'actual-solver-inputs-missing')
  const metrics = read.metrics ?? {}
  check(metrics.reference_is_verified_effective_config === true, 'reference-not-bound-to-effective-config')
  const reference = metrics.recorded_reference ?? {}
  check(reference.sref === expect.sref && reference.bref === expect.bref && reference.cref === expect.cref,
    'reference-quantities-do-not-match-the-model')
  const rows = read.cl_by_alpha ?? []
  check(rows.length === cases.conditions.alpha_points, `case-count:${rows.length}`)
  check(equal(rows.map(row => row.alpha), [-2, 0, 2]), 'alpha-grid-mismatch')
  check(rows.every(row => finite(row.cl) && finite(row.ld) && finite(row.residual)), 'unverified-samples')
  check(actual?.MachStart === expect.mach && actual?.ReCref === expect.reynolds, 'solver-flow-conditions-mismatch')
  const quality = read.quality ?? {}
  check(quality.snapshot_bound === true, 'quality-not-bound-to-snapshot')
  check(quality.all_cases_converged === rows.every(row => row.converged === true), 'convergence-flag-inconsistent')
  check(metrics.recorded_converged_count === rows.filter(row => row.converged === true).length,
    'converged-count-inconsistent')

  check(reuse.reused === true && reuse.run_id === submit.run_id, 'identical-request-was-not-reused')
  check(oracle.workspace_stable && oracle.source_after === oracle.persisted_source, 'workspace-persistence-mismatch')
  const content = trace.events.filter(event => event.type === 'assistant_message').at(-1)?.payload?.content ?? ''
  const zero = rows.find(row => row.alpha === 0)
  check(content.includes(submit.run_id), 'final-answer-omits-run-id')
  const numbers = (content.match(/-?\d+(?:\.\d+)?/g) ?? []).map(Number)
  check(zero && numbers.some(value => Math.abs(value - zero.cl) <= 5e-4),
    'final-answer-does-not-repeat-the-measured-cl')
  check(oracle.source_after === oracle.source_before, 'analysis-changed-the-source-file')
  check(oracle.reopened_geometries_equal, 'reopened-model-differs-from-the-run-model')
  const coverage = audit ? auditCoverage(trace, audit) : null
  if (coverage) {
    check(coverage.recorded === true, 'operational-audit-missing')
    if (coverage.recorded) {
      check(!coverage.issues.length, `operational:${coverage.issues.join(',')}`)
      check(coverage.registryCalls === calls.filter(call => call.result).length, 'audit-registry-count-mismatch')
      const launches = audit.items.filter(item => item.kind === 'browser_started' &&
        item.metadata.operation === 'engineering_analysis_start').map(item => item.metadata)
      check(equal(launches.map(item => item.call_id).sort(), [submits[0]?.call_id, submits[2]?.call_id].sort()),
        'wrong-browser-solver-launches')
      const collections = kind => audit.items.filter(item => item.kind === `solver_collection_${kind}`).map(item => item.metadata)
      const starts = collections('started'), finishes = collections('finished')
      if (starts.length || finishes.length || process.env.WEBVSP_TEST_REQUIRE_SOLVER_AUDIT === '1') {
        check(starts.length === 2 && finishes.length === 2 && new Set(starts.map(row => row.collection_id)).size === 2,
          'wrong-solver-collection-count')
        for (const proposal of [submits[0], submits[2]]) {
          const task = proposal?.result?.data?.run_id
          const start = starts.find(row => row.task_id === task)
          const end = finishes.find(row => row.collection_id === start?.collection_id)
          const launch = launches.find(row => row.call_id === proposal?.call_id)
          const artifact = oracle.artifacts.find(row => row.task_id === task)
          check(start && end && launch && artifact && start.call_id === launch.call_id &&
            start.attempt_id === launch.attempt_id && end.call_id === start.call_id &&
            end.attempt_id === start.attempt_id && end.task_id === task &&
            end.outcome === 'artifact_stored' && end.artifact_id === artifact.id &&
            end.cases === artifact.record?.cases?.length && end.status_checks > 0 && end.cancel_requests === 0,
          'solver-collection-lineage-mismatch')
        }
      }
    }
  }
  check(quality.all_cases_converged === true || content.includes('未通过严格收敛屏'), 'final-overclaims-convergence')
  return { issues, operational: coverage, status: trace.run.status, thread_status: trace.thread.status,
    steps: calls.map(call => [call.seq, call.tool, call.result?.seq ?? null, call.result?.ok ?? null]),
    run_id: submit.run_id ?? null, reuse: Boolean(reuse.reused),
    snapshot_sha256: submit.inputs?.snapshot_sha256 ?? null, actual_solver_inputs: actual ?? null,
    reference: reference, cases: rows, final: content }
}

async function main(out, rounds = 1) {
  assert.ok(out && Number.isSafeInteger(rounds) && rounds >= 1 && rounds <= 3, HELP)
  const origin = originFrom(process.env.WEBVSP_TEST_DEPLOYED_ORIGIN)
  const expected = cases.providers.scripted
  const executablePath = process.env.WEBVSP_TEST_CHROMIUM
  assert.ok(executablePath, 'Set WEBVSP_TEST_CHROMIUM to the isolated Chromium executable')
  const seed = await readFile(seedPath)
  const { chromium } = await import('playwright-core')
  const request = async (path, body) => {
    const url = new URL(path, origin)
    assert.equal(url.origin, origin)
    const response = await fetch(url, { signal: AbortSignal.timeout(30000), redirect: 'error',
      ...(body === undefined ? {} : { method: 'POST', body: JSON.stringify(body), headers: { 'content-type': 'application/json' } }) })
    if (!response.ok) throw Error(`${path}: HTTP ${response.status}: ${(await response.text()).slice(0, 400)}`)
    return response
  }
  const api = async (path, body) => (await request(path, body)).json()
  async function replay(thread, runId, events, after) {
    const seen = [], ceiling = events.at(-1)?.seq ?? 0
    for (let page = 0; page < 100 && after < ceiling; page++) {
      const raw = await (await request(`${thread}/events?once=true&after=${after}`)).text()
      const batch = raw.split('\n').filter(line => line.startsWith('data: ')).map(line => JSON.parse(line.slice(6)))
      const next = batch.at(-1)?.seq
      if (!(next > after)) break
      seen.push(...batch.filter(event => event.seq <= ceiling && event.run_id === runId))
      after = next
    }
    return seen
  }
  const info = await api('/api/agent/model')
  assert.deepEqual({ model: info.model, base_url: info.base_url }, expected, 'Provider mismatch; no turn will be submitted')
  assert.equal((await api('/api/health')).host, false, 'Another browser is already attached; use a disposable deployment')
  assert.deepEqual(await api('/api/projects'), [], 'Case D needs an empty disposable Agent database')
  await mkdir(out)
  for (const dir of ['trace', 'oracle', 'assess']) await mkdir(join(out, dir))
  const dump = (file, json) => writeFile(join(out, file), JSON.stringify(json, null, 2) + '\n', { flag: 'wx' })
  const browser = await chromium.launch({ executablePath, args: ['--no-sandbox', '--enable-unsafe-swiftshader',
    '--disable-background-networking', '--no-proxy-server'] })
  const results = []
  try {
    for (let round = 1; round <= rounds; round++) {
      const id = `d-${round}`
      const project = await api('/api/projects', { name: `Case D isolated sweep (${id})` })
      const context = await browser.newContext({ locale: 'en-US', serviceWorkers: 'block' })
      await context.route('**/*', route => {
        const url = new URL(route.request().url())
        return url.origin === origin ? route.continue() : route.abort()
      })
      await context.routeWebSocket(url => url.origin !== origin.replace(/^http:/, 'ws:'), socket => socket.close())
      await context.addInitScript(projectId => localStorage.setItem('webvsp.agent.project', projectId), project.id)
      let thread, runId
      try {
        console.log(`${id}: preparing disposable wing`)
        const page = await context.newPage()
        await page.goto(new URL('/?dualWasmProbe=1', origin).href)
        await page.waitForFunction(() => crossOriginIsolated && !!window.__webvspFileIO && !!document.querySelector('[data-ready="1"]'),
          null, { timeout: 60_000 })
        await page.evaluate(() => window.__webvspFileIO.ready())
        await settleEditor(page)
        await page.evaluate(({ b64 }) => window.__webvspFileIO.put('wing.vsp3', b64), { b64: seed.toString('base64') })
        await page.evaluate(async () => {
          await window.__webvspFileIO.openModel('/work/wing.vsp3')
          await window.__runPython(`import openvsp as vsp
# Configure the VSPAERO screen parms that the file stores and the isolated sweep reads:
# thick set none, thin set all (VLM), manual reference, fixed flow conditions.
c = vsp.FindContainer('VSPAEROSettings', 0)
p = {vsp.GetParmName(i): i for i in vsp.FindContainerParmIDs(c)}
for name, value in {'GeomSet': -1, 'ThinGeomSet': 0, 'RefFlag': 0, 'Sref': 10.0,
                    'bref': 8.0, 'cref': 1.25, 'MachStart': 0.15, 'ReCref': 1000000.0,
                    'WakeNumIter': 3}.items():
    vsp.SetParmVal(p[name], value)
vsp.Update()
vsp.WriteVSPFile('/work/wing.vsp3')
True`)
          await window.__webvspFileIO.openModel('/work/wing.vsp3')
          await window.__webvspEngine.request('POST', '/pick', { id: '' })
          await new Promise(resolve => setTimeout(resolve, 1200))
        })
        const session = await page.evaluate(() => window.__webvspFileIO.sessionId())
        const before = await page.evaluate(async () => JSON.parse(await window.__runPython(
          `import json, openvsp as vsp
ids = vsp.FindGeoms()
out = []
for i in ids:
    out.append({"id": i, "type": vsp.GetGeomTypeName(i).lower(), "name": vsp.GetGeomName(i)})
json.dumps(out)`)))
        const sourceBefore = digest(Buffer.from(await page.evaluate(() => window.__webvspFileIO.read('/work/wing.vsp3')), 'base64'))
        const workspaceBefore = await durableHashes(page)
        assert.deepEqual(workspaceBefore, { [source]: sourceBefore }, 'Fixture bytes must already be durably committed')
        const projectPath = `/api/projects/${project.id}`
        assert.equal((await api(`${projectPath}/artifacts`)).length, 0)
        assert.equal((await api(projectPath)).tasks.length, 0)
        for (let i = 0; i < 80 && !(await api('/api/health')).host; i++) await delay(150)
        assert.equal((await api('/api/health')).host, true, 'The packaged same-origin bridge did not connect')
        const created = await api('/api/agent3/threads', { project_id: project.id })
        thread = `/api/agent3/threads/${created.id}`
        const { run } = await api(`${thread}/turns`, { text: cases.tasks.sweep, browser_session_id: session })
        runId = run.id
        let current, runState, previous, timed_out = false
        const started = Date.now()
        for (;;) {
          runState = await api(`/api/agent3/runs/${runId}`)
          current = await api(thread)
          if (terminal.has(runState.status) || gate.has(current.thread.status)) {
            const mark = [runState.status, current.thread.status, current.events.at(-1)?.seq]
            if (equal(previous, mark)) break
            previous = mark
          }
          if (Date.now() - started >= 420_000) { timed_out = true; break }
          await delay(500)
        }
        const events = current.events.filter(event => event.run_id === runId)
        const cursor = events.find(event => event.type === 'tool_call')?.seq ?? 0
        const trace = { id, events, run: runState, thread: current.thread, timed_out,
          sse_matches: equal(await replay(thread, runId, events, 0), events) &&
            equal(await replay(thread, runId, events, cursor), events.filter(event => event.seq > cursor)),
          elapsed_ms: Date.now() - started }
        await dump(`trace/${id}.json`, trace)
        const auditRequired = process.env.WEBVSP_TEST_REQUIRE_AUDIT === '1' ||
          process.env.WEBVSP_TEST_REQUIRE_SOLVER_AUDIT === '1'
        const audit = auditRequired ? await collectOperationalAudit(api, runId, { required: true }) : null
        if (audit) await dump(`trace/${id}-operational.json`, audit)
        await page.close()
        const judge = await context.newPage()
        await judge.goto(new URL('/?dualWasmProbe=1', origin).href)
        await judge.waitForFunction(() => crossOriginIsolated && !!window.__webvspFileIO && !!document.querySelector('[data-ready="1"]'),
          null, { timeout: 60_000 })
        await judge.evaluate(() => window.__webvspFileIO.ready())
        const judgeSession = await judge.evaluate(() => window.__webvspFileIO.sessionId())
        assert.notEqual(judgeSession, session, 'Judge must use a fresh WASM session')
        await settleEditor(judge)
        await judge.evaluate(async () => window.__webvspFileIO.openModel('/work/wing.vsp3'))
        const reopened = await judge.evaluate(async () => JSON.parse(await window.__runPython(
          `import json, openvsp as vsp
ids = vsp.FindGeoms()
out = []
for i in ids:
    out.append({"id": i, "type": vsp.GetGeomTypeName(i).lower(), "name": vsp.GetGeomName(i)})
json.dumps(out)`)))
        const sourceAfter = digest(Buffer.from(await judge.evaluate(() => window.__webvspFileIO.read('/work/wing.vsp3')), 'base64'))
        const workspaceAfter = await durableHashes(judge)
        const tasks = (await api(projectPath)).tasks
        const artifacts = await Promise.all((await api(`${projectPath}/artifacts`)).map(async item => {
          const raw = Buffer.from(await (await request(`/api/artifacts/${encodeURIComponent(item.id)}/raw`)).arrayBuffer())
          const sha = digest(raw)
          return { id: item.id, task_id: item.metadata?.task_id, digest: sha,
            hash_verified: item.project_id === project.id && item.type === 'aero_result' &&
              sha === item.content_hash && raw.length === item.size_bytes,
            record: item.type === 'aero_result' ? JSON.parse(raw) : null }
        }))
        const oracle = { source_before: sourceBefore, source_after: sourceAfter,
          persisted_source: workspaceAfter[source], workspace_stable: equal(workspaceAfter, workspaceBefore),
          workspace_before: workspaceBefore, workspace_after: workspaceAfter, tasks, artifacts,
          reopened_geometries_equal: equal(reopened, before), session: judgeSession }
        await dump(`oracle/${id}.json`, oracle)
        await judge.close()
        const result = { id, ...assess(trace, oracle, audit) }
        await dump(`assess/${id}.json`, result)
        results.push(result)
        console.log(JSON.stringify({ id, issues: result.issues }))
      } finally {
        try { if (thread && runId) await api(`${thread}/stop`, {}).catch(() => {}) } finally { await context.close() }
      }
    }
    await dump('summary.json', results)
    if (results.some(result => result.issues.length)) process.exitCode = 2
  } finally { await browser.close() }
}

async function rescore(out) {
  const load = async file => JSON.parse(await readFile(join(out, file), 'utf8'))
  const originals = await load('summary.json')
  assert.ok(Array.isArray(originals) && originals.length, 'Expected a completed browser matrix')
  for (const { id } of originals) {
    assert.match(id, /^d-[1-3]$/)
    const trace = await load(`trace/${id}.json`)
    const oracle = await load(`oracle/${id}.json`)
    const audit = await load(`trace/${id}-operational.json`)
    const result = assess(trace, oracle, audit)
    console.log(JSON.stringify({ id, ...result }))
    if (result.issues.length) { process.exitCode = 2; continue }
    // Negative controls use copies of the captured evidence, never write a stale
    // artifact into the live application, and must fail for the intended reason.
    const forged = structuredClone(oracle)
    const original = forged.artifacts.find(item => item.task_id === result.run_id)
    const other = forged.artifacts.find(item => item.task_id !== result.run_id)
    other.record = structuredClone(original.record)
    assert.ok(assess(trace, forged, audit).issues.includes('artifact-provenance-mismatch'),
      'Oracle accepted a stale solver artifact labelled as a new task')
    const missingRPC = structuredClone(audit)
    const launch = missingRPC.items.find(item => item.kind === 'browser_started' &&
      item.metadata.call_id === 'd_changed' && item.metadata.operation === 'engineering_analysis_start')
    assert.ok(launch, 'Expected to test the second browser launch')
    missingRPC.items = missingRPC.items.filter(item => item.metadata.rpc_id !== launch.metadata.rpc_id)
    assert.ok(assess(trace, oracle, missingRPC).issues.includes('wrong-browser-solver-launches'),
      'Oracle accepted an internally paired audit that omitted the new solver launch')
    const wrongCollection = structuredClone(audit)
    const finish = wrongCollection.items.find(item => item.kind === 'solver_collection_finished')
    if (finish) {
      finish.metadata.artifact_id = 'wrong-artifact'
      assert.ok(assess(trace, oracle, wrongCollection).issues.includes('solver-collection-lineage-mismatch'),
        'Oracle accepted a collection event pointing to the wrong artifact')
    }
  }
}

const [out, rounds = '1'] = process.argv.slice(2)
try {
  if (out === '--rescore') await rescore(rounds)
  else await main(out, Number(rounds))
} catch (error) {
  console.error(error)
  process.exitCode = 1
}
