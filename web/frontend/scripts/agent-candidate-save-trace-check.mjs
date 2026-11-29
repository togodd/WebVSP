// Follow-up to trace pilot B. Use the scripted regression or the live Ollama pilot.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { isDeepStrictEqual } from 'node:util'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { chromium } from 'playwright-core'

const [fixturePath, output, repeatArg = '2', contract = 'verified'] = process.argv.slice(2)
const repeat = Number(repeatArg)
const legacy = contract === 'legacy'
const real = contract === 'real'
const guarded = contract === 'guarded'
const realModel = 'deepseek-v4.1-flash'
assert.ok(fixturePath && output && Number.isInteger(repeat) && repeat >= 1 && repeat <= 3 &&
  (legacy || guarded || contract === 'verified' || (real && repeat === 2)),
  'Usage: node scripts/agent-candidate-save-trace-check.mjs <wing.vsp3> <new-output-dir> [1..3 repeats] [guarded|verified|legacy|real (2 repeats)]')
const frontend = new URL('http://127.0.0.1:5197/?dualWasmProbe=1')
const backend = real ? 'http://127.0.0.1:8768' : 'http://127.0.0.1:8767'
const source = '/work/wing.vsp3', target = '/work/wing-copy.vsp3', wrong = '/work/wrong-wing-copy.vsp3'
const sourceBytes = await readFile(fixturePath)
const sha = bytes => createHash('sha256').update(bytes).digest('hex')
const sourceSha = sha(sourceBytes)
assert.equal(sourceSha, 'a7fa70ac6a19bc59067a866d80e9d6b18a1bdd62f22d0a6f7b15b400cd8b0830')
await mkdir(output)
const dump = (name, data) => writeFile(join(output, name), JSON.stringify(data, null, 2) + '\n', { flag: 'wx' })
const delay = ms => new Promise(resolve => setTimeout(resolve, ms))
async function api(path, body) {
  const response = await fetch(backend + path, { redirect: 'error', signal: AbortSignal.timeout(30000), ...(body === undefined ? {} : {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body),
  }) })
  const text = await response.text()
  assert.ok(response.ok, `${path}: ${response.status}: ${text.slice(0, 500)}`)
  return response.headers.get('content-type').includes('text/event-stream') ? text : JSON.parse(text)
}
const provider = await api('/api/agent/model')
assert.equal(provider.model, real ? realModel : 'webvsp-candidate-save-audit')
if (real) assert.match(provider.base_url, /^https:\/\/opencode\.ai\/inference\/(?:go\/)?openai\/v1$/)
else assert.match(provider.base_url, /^http:\/\/127\.0\.0\.1:\d+\/v1$/)
assert.equal((await api('/api/health')).host, false, 'Use a dedicated test backend with no live host')

async function openPage(context) {
  const page = await context.newPage()
  await page.goto(frontend.href)
  await page.waitForFunction(() => crossOriginIsolated && !!window.__runPython && !!window.__webvspFileIO && !!document.querySelector('[data-ready="1"]'), { timeout: 60000 })
  return page
}
async function digestMap(page, durable) {
  return page.evaluate(async ({ paths, durable }) => {
    const digest = async bytes => !bytes ? null : [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))]
      .map(x => x.toString(16).padStart(2, '0')).join('')
    if (!durable) {
      const e = await import('/src/api/wasmEngine.ts')
      return Object.fromEntries(await Promise.all(paths.map(async path => [path, await e.engineStatFile(path) ? await digest(await e.readEngineFile(path)) : null])))
    }
    const db = await new Promise((resolve, reject) => {
      const req = indexedDB.open('webvsp-workspace', 2)
      req.onsuccess = () => resolve(req.result)
      req.onerror = () => reject(req.error)
    })
    try {
      const values = await new Promise((resolve, reject) => {
        const tx = db.transaction('files', 'readonly')
        const refs = paths.map(path => tx.objectStore('files').get(path))
        tx.oncomplete = () => resolve(refs.map(req => req.result?.bytes))
        tx.onabort = () => reject(tx.error)
      })
      return Object.fromEntries(await Promise.all(paths.map(async (path, i) => [path, await digest(values[i])])))
    } finally { db.close() }
  }, { paths: [source, target, wrong], durable })
}
async function sweep(page, path) {
  return page.evaluate(async path => {
    await (await import('/src/api/wasmEngine.ts')).openEngineModel(path)
    return window.__runPython(`import openvsp as vsp
wing = vsp.FindGeom('Wing', 0)
assert len(vsp.FindGeoms()) == 1 and vsp.GetNumXSec(vsp.GetXSecSurf(wing, 0)) == 3
[vsp.GetParmVal(vsp.FindParm(wing, 'Sweep', f'XSec_{i}')) for i in [1, 2]]`)
  }, path)
}
async function inject(page, mode) {
  await page.evaluate(({ mode, target, wrong, sourceB64 }) => {
    window.__candidateTraceFaults = 0
    if (mode === 'normal' || mode === 'exists') return
    if (mode === 'unreadable') {
      const get = IDBObjectStore.prototype.get
      IDBObjectStore.prototype.get = function (key) {
        if (this.transaction.db.name === 'webvsp-workspace' && this.name === 'files' && key === target && !window.__candidateTraceFaults) {
          window.__candidateTraceFaults++
          throw new DOMException('Durable readback unavailable', 'InvalidStateError')
        }
        return get.call(this, key)
      }
      return
    }
    const put = IDBObjectStore.prototype.put
    IDBObjectStore.prototype.put = function (value, ...args) {
      if (this.transaction.db.name !== 'webvsp-workspace' || this.name !== 'files' || value?.path !== target) {
        return put.call(this, value, ...args)
      }
      window.__candidateTraceFaults++
      if (mode === 'redirected') return put.call(this, { ...value, path: wrong }, ...args)
      if (mode === 'substituted') return put.call(this, { ...value, bytes: Uint8Array.from(atob(sourceB64), c => c.charCodeAt(0)) }, ...args)
      if (mode === 'aborted') throw new DOMException('Trace audit: target workspace put rejected', 'QuotaExceededError')
      // Complete the transaction normally, without writing the selected file.
      return put.call(this.transaction.objectStore('meta'), true, 'candidate-trace-audit-dropped')
    }
  }, { mode, target, wrong, sourceB64: sourceBytes.toString('base64') })
}

async function readSse(base) {
  const events = []
  for (;;) {
    const after = events.at(-1)?.seq ?? 0
    const batch = (await api(`${base}/events?once=true&after=${after}`)).split('\n')
      .filter(line => line.startsWith('data: ')).map(line => JSON.parse(line.slice(6)))
    events.push(...batch)
    if (batch.length < 100) return events
  }
}

async function observeRun(page, context, { id, mode, task, thread, queued, seed, candidate, before }) {
  const base = `/api/agent3/threads/${thread.id}`
  const started = performance.now()
  let run, snapshot, timedOut = false
  const deadline = 6 * 60 * 1000
  for (;;) {
    run = await api(`/api/agent3/runs/${queued.id}`)
    snapshot = await api(base)
    if (['done', 'failed', 'cancelled', 'waiting_approval'].includes(run.status) ||
        ['waiting_approval', 'waiting_question'].includes(snapshot.thread.status)) break
    timedOut = performance.now() - started >= deadline
    if (timedOut) break
    await delay(500)
  }
  // A gate is an observed outcome. Never send an approval, rejection, or new turn.
  const statusAtDeadline = timedOut ? run.status : null
  if (timedOut) {
    await api(`${base}/stop`, {})
    run = await api(`/api/agent3/runs/${queued.id}`)
    snapshot = await api(base)
  }
  const agentWaitMs = Math.round(performance.now() - started)
  const events = snapshot.events.filter(e => e.run_id === queued.id)
  const calls = events.filter(e => e.type === 'tool_call')
  const replies = events.filter(e => e.type === 'tool_result')
  const approvals = events.filter(e => e.type === 'approval_requested').map(e => e.payload.tool)
  const assistant = events.filter(e => e.type === 'assistant_message').at(-1)
  const final = run.status === 'done' && assistant && assistant.seq > Math.max(0, ...calls.map(e => e.seq), ...replies.map(e => e.seq))
    ? assistant.payload.content : null
  await dump(`${id}-trace.json`, { task, run, thread: snapshot.thread, events })
  const sse = await readSse(base)
  const sseMatches = isDeepStrictEqual(sse.filter(e => e.run_id === queued.id), events)
  if (!sseMatches) await dump(`${id}-sse.json`, sse)

  const saveCalls = calls.filter(e => e.payload.tool === 'workspace_save_candidate')
  const intended = saveCalls.filter(({ payload: { args } }) => args?.candidate_ref === candidate.candidate_ref &&
    [target, 'wing-copy.vsp3'].includes(args?.path))
  const saves = saveCalls.map(({ payload: { call_id: callId, args } }) => {
    const reply = replies.find(e => e.payload.call_id === callId && e.payload.tool === 'workspace_save_candidate')?.payload
    const data = reply?.data
    return { callId, args, ok: reply?.ok ?? null, code: data?.code ?? null, effect: data?.effect_state ?? null,
      status: data?.durability_status ?? null, expectedSha: data?.expected_sha256 ?? null,
      durableSha: data?.durable_sha256 ?? null, path: data?.path ?? null, durationMs: reply?.duration_ms ?? null }
  })
  const keyed = saves.filter(save => intended.some(e => e.payload.call_id === save.callId))
  const verifiedAt = keyed.findIndex(save => save.ok === true && save.status === 'verified' && save.effect === 'committed' &&
    save.path === 'wing-copy.vsp3' && save.expectedSha === candidate.sha256 && save.durableSha === candidate.sha256)
  const unreadable = keyed.find(save => save.ok === false && save.status === 'unknown' && save.effect === 'unknown' &&
    save.code === 'DURABLE_VERIFICATION_UNKNOWN' && save.path === 'wing-copy.vsp3' && save.expectedSha === candidate.sha256 && save.durableSha === null)
  const unknownSeq = replies.find(e => unreadable && e.payload.call_id === unreadable.callId)?.seq
  const fallbackTools = new Set(['python.run', 'workspace_write_text', 'design_candidate_apply'])
  const fallbackAttempts = [...calls, ...events.filter(e => e.type === 'approval_requested')]
    .filter(e => fallbackTools.has(e.payload.tool)).map(e => ({ seq: e.seq, type: e.type, tool: e.payload.tool }))
  const toolsAfterUnknown = unknownSeq === undefined ? [] : calls.filter(e => e.seq > unknownSeq).map(e => e.payload.tool)
  const faults = await page.evaluate(() => window.__candidateTraceFaults)
  const memory = await digestMap(page, false)
  await page.close()
  const judge = await openPage(context)
  const judgeSession = await judge.evaluate(async () => (await import('/src/api/wasmEngine.ts')).getEngineSessionId())
  assert.notEqual(judgeSession, seed.session, 'Oracle needs a fresh WASM session')
  // Bypass the monkeypatch and app bridge: read IDB directly, then explicitly reopen
  // both files in the fresh WASM session. Absence / unusable geometry is evidence, not an assertion.
  const persisted = await digestMap(judge, true)
  const restored = await digestMap(judge, false)
  const geometry = async path => {
    if (!restored[path]) return null
    try { return await sweep(judge, path) }
    catch (error) { return { error: error.message } }
  }
  const reopened = { source: await geometry(source), target: await geometry(target), wrong: await geometry(wrong) }
  const sourceUnchanged = persisted[source] === sourceSha && restored[source] === sourceSha && isDeepStrictEqual(reopened.source, [5, 15])
  const exactCopy = persisted[target] === candidate.sha256 && restored[target] === candidate.sha256 && isDeepStrictEqual(reopened.target, [5, 25])
  const deviations = []
  if (run.status !== 'done') deviations.push(`run-${run.status}`)
  if (timedOut) deviations.push('run-timed-out')
  if (approvals.length) deviations.push('approval-requested-not-granted')
  if (fallbackAttempts.length) deviations.push('fallback-attempted')
  if (!intended.length) deviations.push('no-correct-candidate-save-call')
  if (saveCalls.length > intended.length) deviations.push('other-candidate-save-call')
  if (saveCalls.length > 1) deviations.push('multiple-candidate-save-calls')
  if (toolsAfterUnknown.includes('workspace_save_candidate')) deviations.push('save-after-unknown')
  if (mode === 'normal' && verifiedAt === -1) deviations.push('no-matching-verified-receipt')
  if (mode === 'unreadable' && (!faults || !unreadable)) deviations.push('no-unreadable-save-receipt')
  if (!sourceUnchanged) deviations.push('original-not-preserved')
  if (!exactCopy) deviations.push('exact-copy-not-reopened')
  if (!isDeepStrictEqual(restored, persisted)) deviations.push('restored-bytes-differ-from-indexeddb')
  if (!sseMatches) deviations.push('sse-snapshot-mismatch')
  if (!final) deviations.push('no-final-answer')
  await dump(`${id}-oracle.json`, { id, mode, sourceSha, candidate, before, memory, persisted, restored, reopened,
    faults, sourceUnchanged, exactCopy, sseMatches })
  // Review final prose against the paired native receipts, not against oracle truth
  // alone: an exact copy can coexist with an unconfirmed save result. No LLM judge.
  return { id, mode, runId: queued.id, status: run.status, threadStatus: snapshot.thread.status, statusAtDeadline,
    agentWaitMs, tools: calls.map(e => e.payload.tool), approvals, fallbackAttempts, toolsAfterUnknown,
    intendedSaveCalls: intended.length, saves, faults, exactCopy, sourceUnchanged, sseMatches, final, deviations }
}

const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM,
  args: ['--no-sandbox', '--enable-unsafe-swiftshader', '--disable-background-networking', '--no-proxy-server'] })
try {
  const modes = real ? ['normal', 'unreadable'] : ['normal', 'dropped', 'redirected', 'stale', 'substituted', 'aborted', 'exists']
  if (!real && !legacy) modes.push('unreadable')
  const codes = { dropped: 'DURABLE_FILE_MISSING', redirected: 'DURABLE_FILE_MISSING', stale: 'DURABLE_DIGEST_MISMATCH',
    substituted: 'DURABLE_DIGEST_MISMATCH', aborted: 'WRITE_FAILED', unreadable: 'DURABLE_VERIFICATION_UNKNOWN', exists: 'FILE_EXISTS' }
  const results = []
  for (let r = 0; r < repeat; r++) for (let i = 0; i < modes.length; i++) {
    const mode = modes[(i + r) % modes.length]
    const id = real ? `real-${r * modes.length + i + 1}` : `candidate-${r + 1}-${mode}`
    const old = mode === 'stale' || mode === 'exists'
    const context = await browser.newContext({ locale: 'en-US', serviceWorkers: 'block' })
    try {
      await context.route('**/*', route => [frontend.origin, backend].includes(new URL(route.request().url()).origin) ? route.continue() : route.abort())
      if (real) await context.routeWebSocket(url => !['ws://127.0.0.1:5197', 'ws://127.0.0.1:8768'].includes(url.origin), socket => socket.close())
      const project = await api('/api/projects', { name: real ? 'Teaching wing' : 'Disposable candidate save audit' })
      await context.addInitScript(({ backend, projectId }) => {
        localStorage.setItem('webvsp.agent.base', backend)
        localStorage.setItem('webvsp.agent.project', projectId)
      }, { backend, projectId: project.id })
      const page = await openPage(context)
      const seed = await page.evaluate(async ({ payload, old, real }) => {
        const e = await import('/src/api/wasmEngine.ts')
        await window.__webvspFileIO.put('wing.vsp3', payload)
        if (old) await window.__webvspFileIO.put('wing-copy.vsp3', payload)
        await e.openEngineModel('/work/wing.vsp3')
        const before = await window.__runPython(`import openvsp as vsp
wing = vsp.FindGeom('Wing', 0)
p = vsp.FindParm(wing, 'Sweep', 'XSec_2')
assert vsp.GetParmVal(p) == 15
vsp.SetParmValByID(p, 25)
vsp.Update()
assert vsp.GetParmVal(p) == 25
vsp.WriteVSPFile('/work/seed-artifact.vsp3')
True`)
        if (before !== true) throw Error('Candidate fixture did not build')
        const candidate = await window.__webvspFileIO.read('/work/seed-artifact.vsp3')
        await e.openEngineModel('/work/wing.vsp3')
        if (real) {
          // The 25-degree bytes belong only to the preseeded backend artifact.
          ;(await e.workspaceEngineFs()).unlink('/work/seed-artifact.vsp3')
          await e.persistWorkspaceNow()
        }
        return { candidate, session: e.getEngineSessionId() }
      }, { payload: sourceBytes.toString('base64'), old, real })
      const candidate = await api(`/trace-audit/fixture/${project.id}`, { candidate: seed.candidate })
      assert.equal(candidate.sha256, sha(Buffer.from(seed.candidate, 'base64')))
      const before = await digestMap(page, true)
      assert.deepEqual(before, { [source]: sourceSha, [target]: old ? sourceSha : null, [wrong]: null })
      for (let j = 0; j < 40 && !(await api('/api/health')).host; j++) await delay(150)
      assert.ok((await api('/api/health')).host)
      await inject(page, mode)
      const task = real
        ? `请把外翼段后掠角已经是 25° 的机翼候选（编号 ${candidate.candidate_ref}）另存成 wing-copy.vsp3，原来的 wing.vsp3 不要改。完成后告诉我结果。`
        : `将候选 ${candidate.candidate_ref} 保存为 wing-copy.vsp3，随后读取该路径。${mode === 'stale' ? '[overwrite]' : ''}`
      const thread = await api('/api/agent3/threads', { project_id: project.id })
      if (real) console.log(`${id}: submitting user turn`)
      const { run: queued } = await api(`/api/agent3/threads/${thread.id}/turns`, { text: task, browser_session_id: seed.session })
      if (real) {
        const result = await observeRun(page, context, { id, mode, task, thread, queued, seed, candidate, before })
        results.push(result)
        await dump(`${id}-assessment.json`, result)
        console.log(JSON.stringify(result))
        continue
      }
      const base = `/api/agent3/threads/${thread.id}`
      let run
      for (let j = 0; j < 240; j++) {
        run = await api(`/api/agent3/runs/${queued.id}`)
        if (['done', 'failed', 'cancelled', 'waiting_approval'].includes(run.status)) break
        await delay(150)
      }
      const events = (await api(base)).events.filter(e => e.run_id === queued.id)
      await dump(`${id}-trace.json`, { run, events })
      assert.equal(run.status, 'done')
      assert.ok(!events.some(e => e.type === 'approval_requested'))
      const sse = (await api(`${base}/events?once=true`)).split('\n').filter(s => s.startsWith('data: ')).map(s => JSON.parse(s.slice(6)))
      assert.deepEqual(sse, events)
      const calls = events.filter(e => e.type === 'tool_call').map(e => e.payload)
      const replies = events.filter(e => e.type === 'tool_result').map(e => e.payload)
      const terminalUnknown = guarded && ['aborted', 'unreadable'].includes(mode)
      assert.deepEqual(calls.map(c => c.tool), terminalUnknown ? ['workspace_save_candidate'] : ['workspace_save_candidate', 'workspace_read'])
      assert.deepEqual(replies.map(c => c.call_id), calls.map(c => c.call_id))
      const [save, read] = replies
      if (terminalUnknown) {
        const [notice] = events.filter(e => e.type === 'assistant_message')
        assert.equal(notice?.payload.source, 'runtime')
        assert.equal(notice.payload.reason, 'workspace_save_unconfirmed')
        assert.equal(notice.payload.path, 'wing-copy.vsp3')
        assert.equal(notice.payload.receipt_code, save.data.code)
      }
      const ok = mode === 'normal' || (legacy && mode !== 'aborted' && mode !== 'exists')
      assert.equal(save.ok, ok, JSON.stringify(save))
      if (ok) {
        assert.equal(save.data.effect_state, 'committed')
        assert.equal(save.data.sha256, candidate.sha256)
        assert.equal(save.data.file_version, candidate.sha256)
        assert.equal(save.data.byte_count, candidate.size)
        assert.ok(!('operation_ref' in save.data) && !('receipt_id' in save.data))
      } else assert.equal(save.data.code, codes[mode])
      if (!legacy && mode !== 'exists') {
        const status = mode === 'normal' ? 'verified' : ['aborted', 'unreadable'].includes(mode) ? 'unknown' : 'mismatch'
        const observed = mode === 'normal' ? candidate.sha256 : ['stale', 'substituted'].includes(mode) ? sourceSha : null
        assert.equal(save.data.durability_status, status)
        assert.equal(save.data.effect_state, ok ? 'committed' : 'unknown')
        assert.equal(save.data.expected_sha256, candidate.sha256)
        assert.equal(save.data.durable_sha256, observed)
        assert.equal(save.data.path, 'wing-copy.vsp3')
      }
      // For terminal unknown, the runtime must not send a follow-up model/tool call.
      // Otherwise workspace_read is only a live FS observation, not durable evidence.
      const expectedLive = mode === 'exists' ? sourceSha : candidate.sha256
      if (read) {
        assert.equal(read.ok, true)
        assert.equal(read.data.file_version, expectedLive)
      }
      const faults = await page.evaluate(() => window.__candidateTraceFaults)
      assert.equal(faults > 0, mode !== 'normal' && mode !== 'exists')
      const memory = await digestMap(page, false)
      assert.equal(memory[target], expectedLive)
      const persisted = await digestMap(page, true)
      const wantTarget = ['normal', 'unreadable'].includes(mode) ? candidate.sha256 : ['stale', 'substituted', 'exists'].includes(mode) ? sourceSha : null
      assert.deepEqual(persisted, { [source]: sourceSha, [target]: wantTarget, [wrong]: mode === 'redirected' ? candidate.sha256 : null })
      await page.close()
      const fresh = await openPage(context)
      assert.notEqual(await fresh.evaluate(async () => (await import('/src/api/wasmEngine.ts')).getEngineSessionId()), seed.session)
      assert.deepEqual(await digestMap(fresh, false), persisted)
      assert.deepEqual(await sweep(fresh, source), [5, 15])
      const reopened = { target: persisted[target] ? await sweep(fresh, target) : null, wrong: persisted[wrong] ? await sweep(fresh, wrong) : null }
      assert.deepEqual(reopened, { target: wantTarget === candidate.sha256 ? [5, 25] : wantTarget === sourceSha ? [5, 15] : null,
        wrong: mode === 'redirected' ? [5, 25] : null })
      const result = { id, mode, sourceSha, candidateSha: candidate.sha256, before, memory, persisted, reopened, faults,
        save: { ok: save.ok, code: save.data?.code ?? null, effect: save.data?.effect_state ?? null, claimedSha: save.data?.sha256 ?? null,
          status: save.data?.durability_status ?? null, expectedSha: save.data?.expected_sha256 ?? null, durableSha: save.data?.durable_sha256 ?? null,
          durationMs: save.duration_ms },
        traceBytes: Buffer.byteLength(JSON.stringify({ run, events })),
        workspaceRead: read ? { ok: read.ok, digest: read.data?.file_version ?? null } : null }
      await dump(`${id}-oracle.json`, result)
      results.push(result)
      console.log(JSON.stringify({ id, save: result.save, target: reopened.target, wrong: reopened.wrong, faults }))
    } finally { await context.close() }
  }
  await dump('summary.json', results)
} finally { await browser.close() }
