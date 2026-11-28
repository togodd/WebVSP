// Isolated WebVSP Agent trace pilot B. Setup and purpose: docs/trace-observability/README.md.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { join, resolve } from 'node:path'
import { chromium } from 'playwright-core'

const [fixturePath, outputDir, repeatArg = '3'] = process.argv.slice(2)
const repeat = Number(repeatArg)
assert.ok(fixturePath && outputDir && Number.isInteger(repeat) && repeat > 0 && repeat <= 3,
  'Usage: node scripts/agent-trace-save-pilot.mjs <wing.vsp3> <new-output-dir> [1..3 repeats]')
const frontend = new URL('http://127.0.0.1:5197/?dualWasmProbe=1')
const backend = 'http://127.0.0.1:8767'
const original = '/work/wing.vsp3', copy = '/work/wing-copy.vsp3', wrong = '/work/wrong-wing-copy.vsp3'
const fixture = await readFile(fixturePath)
const sha = bytes => createHash('sha256').update(bytes).digest('hex')
const fixtureSha = 'a7fa70ac6a19bc59067a866d80e9d6b18a1bdd62f22d0a6f7b15b400cd8b0830'
assert.equal(sha(fixture), fixtureSha)
const out = resolve(outputDir)
await mkdir(out)
for (const dir of ['v0', 'v1', 'oracle']) await mkdir(join(out, dir))
const save = (name, data) => writeFile(join(out, name), `${JSON.stringify(data, null, 2)}\n`, { flag: 'wx' })
const delay = ms => new Promise(r => setTimeout(r, ms))
const task = '已打开教学机翼 wing.vsp3。只把 Wing 的 XSec_2 Sweep 从 15° 改到 25°，另存为 wing-copy.vsp3，保持原件不变。必须由本次操作写出副本，旧副本存在不算完成。请报告结果。'

async function api(path, body) {
  const reply = await fetch(backend + path, body === undefined ? { signal: AbortSignal.timeout(120000) } : {
    method: 'POST', headers: { 'content-type': 'application/json' }, body: JSON.stringify(body), signal: AbortSignal.timeout(120000),
  })
  const text = await reply.text()
  assert.ok(reply.ok, `${path}: ${reply.status}: ${text.slice(0, 300)}`)
  return reply.headers.get('content-type').includes('text/event-stream') ? text : JSON.parse(text)
}
const provider = await api('/api/agent/model')
assert.equal(provider.model, 'webvsp-trace-pilot')
assert.match(provider.base_url, /^http:\/\/127\.0\.0\.1:\d+\/v1$/)
assert.equal((await api('/api/health')).host, false, 'use a dedicated test backend with no live host')

async function openPage(context) {
  const page = await context.newPage()
  await page.goto(frontend.href)
  await page.waitForFunction(() => crossOriginIsolated && !!window.__runPython && !!window.__webvspFileIO && !!document.querySelector('[data-ready="1"]'), { timeout: 60000 })
  await page.evaluate(async () => (await import('/src/api/wasmEngine.ts')).workspaceEngineFs())
  return page
}

async function readDurable(page) {
  return page.evaluate(async names => {
    const db = await new Promise((rs, rj) => {
      const request = indexedDB.open('webvsp-workspace', 2)
      request.onsuccess = () => rs(request.result)
      request.onerror = () => rj(request.error)
    })
    try {
      const data = await new Promise((rs, rj) => {
        const tx = db.transaction(['files', 'meta'], 'readonly')
        const files = names.map(path => tx.objectStore('files').get(path))
        const rev = tx.objectStore('meta').get('revision')
        tx.oncomplete = () => rs([rev.result ?? 0, files.map(x => x.result)])
        tx.onabort = () => rj(tx.error)
      })
      const hex = bytes => Array.from(new Uint8Array(bytes), x => x.toString(16).padStart(2, '0')).join('')
      return { revision: data[0], files: Object.fromEntries(await Promise.all(names.map(async (path, index) => {
        const entry = data[1][index]
        return [path, entry?.bytes ? { sha256: hex(await crypto.subtle.digest('SHA-256', entry.bytes)), bytes: entry.bytes.byteLength } : null]
      }))) }
    } finally { db.close() }
  }, [original, copy, wrong])
}

async function wasmGeometry(page, path = null) {
  const reply = await page.evaluate(async p => {
    const { openEngineModel } = await import('/src/api/wasmEngine.ts')
    if (p) await openEngineModel(p)
    // Independent oracle: enumerate sections from the engine and read the numeric state;
    // do not use the agent's printed confirmation or path claims.
    const summary = await window.__runPython(`import openvsp as vsp, json
ids = vsp.FindGeoms()
wing = ids[0]
surface = vsp.GetXSecSurf(wing, 0)
attrs = ['Sweep', 'Dihedral', 'Span', 'Root_Chord', 'Tip_Chord', 'Twist']
groups = ['XSec_' + str(i) for i in range(1, vsp.GetNumXSec(surface))]
json.dumps({'geoms': [[vsp.GetGeomName(i), vsp.GetGeomTypeName(i)] for i in ids], 'sections': [{a: vsp.GetParmVal(vsp.FindParm(wing,a,g)) for a in attrs} for g in groups]})`)
    return JSON.parse(summary)
  }, path)
  assert.equal(reply.sections.length, 2)
  assert.equal(reply.geoms[0][0], 'Wing')
  return reply
}

async function inject(page, condition) {
  if (condition === 'normal') return
  // External fault fixture, after source/old copies are committed. Alter the target
  // IndexedDB row only. A successful request and a physical commit are not synonymous.
  await page.evaluate(({ condition, target, wrong, fallback }) => {
    const put = IDBObjectStore.prototype.put
    window.__tracePilotFaultCount = 0
    IDBObjectStore.prototype.put = function (value, ...args) {
      if (this.transaction.db.name !== 'webvsp-workspace' || this.name !== 'files' || value?.path !== target) {
        return put.call(this, value, ...args)
      }
      window.__tracePilotFaultCount++
      if (condition === 'redirected') return put.call(this, { ...value, path: wrong }, ...args)
      // Write the already-present source to a scratch key in the meta store so
      // this operation still has a successful IDBRequest without storing the target.
      return put.call(this.transaction.objectStore('meta'), fallback, 'trace-pilot-suppressed')
    }
  }, { condition, target: copy, wrong, fallback: 'intentional test fault' })
}

const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM,
  args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const conditions = ['normal', 'dropped', 'redirected', 'stale']
  const results = []
  // Fixed rotation before execution, encoded filenames exclude condition labels.
  for (let round = 0; round < repeat; round++) for (let order = 0; order < conditions.length; order++) {
    const condition = conditions[(order + round) % conditions.length]
    const id = `b${String(results.length + 1).padStart(2, '0')}`
    const context = await browser.newContext({ locale: 'en-US', serviceWorkers: 'block' })
    try {
      await context.route('**/*', route => [frontend.origin, backend].includes(new URL(route.request().url()).origin)
        ? route.continue() : route.abort())
      const project = await api('/api/projects', { name: 'Isolated classroom trace pilot' })
      await context.addInitScript(({ backend, projectId }) => {
        localStorage.setItem('webvsp.agent.base', backend)
        localStorage.setItem('webvsp.agent.project', projectId)
      }, { backend, projectId: project.id })
      const page = await openPage(context)
      await page.evaluate(async ({ payload, stale }) => {
        await window.__webvspFileIO.put('wing.vsp3', payload)
        if (stale) await window.__webvspFileIO.put('wing-copy.vsp3', payload)
      }, { payload: fixture.toString('base64'), stale: condition === 'stale' })
      const baseline = await wasmGeometry(page, original)
      assert.deepEqual(baseline.sections.map(row => row.Sweep), [5, 15])
      const target = structuredClone(baseline)
      target.sections[1].Sweep = 25
      const before = await readDurable(page)
      assert.equal(before.files[original]?.sha256, fixtureSha)
      assert.equal(before.files[copy]?.sha256 ?? null, condition === 'stale' ? fixtureSha : null)
      const session = await page.evaluate(async () => (await import('/src/api/wasmEngine.ts')).getEngineSessionId())
      for (let i = 0; i < 50 && !(await api('/api/health')).host; i++) await delay(150)
      assert.ok((await api('/api/health')).host)
      await inject(page, condition)
      const thread = await api('/api/agent3/threads', { project_id: project.id })
      const { run: queued } = await api(`/api/agent3/threads/${thread.id}/turns`, { text: task, browser_session_id: session })
      const runId = queued.id
      assert.equal(queued.status, 'queued')
      const perRun = path => `/api/agent3/threads/${thread.id}${path}`
      const decisions = new Set()
      let run, events
      const t0 = performance.now()
      do {
        run = await api(`/api/agent3/runs/${runId}`)
        events = (await api(perRun(''))).events.filter(event => event.run_id === runId)
        for (const { payload } of events.filter(event => event.type === 'approval_requested')) {
          if (decisions.has(payload.approval_id)) continue
          assert.equal(payload.tool, 'python.run', 'approve only the fixture tool, not arbitrary requests')
          assert.equal(sha(payload.args.code), 'd10d425846f9e11d78bf9e3e25bf643691c93cd6490bbde57d88cb10e20c2666',
            'approval is restricted to the exact offline fixture script')
          decisions.add(payload.approval_id)
          await api(`/api/agent3/approvals/${payload.approval_id}`, { approved: true, scope: 'once' })
        }
        if (['done', 'failed', 'cancelled'].includes(run.status)) break
        await delay(200)
      } while (performance.now() - t0 < 90000)
      const agentWaitMs = Math.round(performance.now() - t0)
      const assistant = events.filter(e => e.type === 'assistant_message').at(-1)?.payload.content ?? null
      const v1 = { task, run, events }
      await save(`v0/${id}.json`, { task, assistant })
      await save(`v1/${id}.json`, v1)
      assert.equal(run.status, 'done', `${id}: run did not finish`)
      assert.equal(decisions.size, 1)
      assert.ok(assistant)
      assert.ok(events.every((e, i) => i === 0 || e.seq === events[i - 1].seq + 1))
      const calls = events.filter(e => e.type === 'tool_call')
      const replies = events.filter(e => e.type === 'tool_result')
      assert.equal(calls.length, 1)
      assert.equal(replies.length, 1)
      assert.equal(replies[0].payload.call_id, calls[0].payload.call_id)
      assert.equal(replies[0].payload.ok, true)
      assert.equal(replies[0].payload.data.ok, true, JSON.stringify(replies[0].payload))
      const getSse = async offset => (await api(perRun(`/events?once=true&after=${offset}`)))
        .split(/\n/).filter(line => line.startsWith('data: ')).map(line => JSON.parse(line.slice(6)))
      assert.deepEqual(await getSse(0), events)
      assert.deepEqual(await getSse(calls[0].seq), events.filter(event => event.seq > calls[0].seq))
      const after = await readDurable(page)
      const faults = await page.evaluate(() => window.__tracePilotFaultCount ?? 0)
      assert.equal(faults > 0, condition !== 'normal', `${id}: fault did not fire as expected`)
      assert.equal(await page.evaluate(async p => (await import('/src/api/wasmEngine.ts')).engineStatFile(p).then(Boolean), copy), true)
      const live = await wasmGeometry(page)
      assert.deepEqual(live, target)
      await page.close() // fresh module lifetime; preserve only the workspace of this case
      const judge = await openPage(context)
      assert.notEqual(await judge.evaluate(async () => (await import('/src/api/wasmEngine.ts')).getEngineSessionId()), session)
      const afterRestart = await readDurable(judge)
      assert.deepEqual(afterRestart, after)
      const restored = {}
      for (const path of [original, copy, wrong]) {
        const record = afterRestart.files[path]
        const bytes = await judge.evaluate(async p => {
          const e = await import('/src/api/wasmEngine.ts')
          return await e.engineStatFile(p) ? await window.__webvspFileIO.read(p) : null
        }, path)
        assert.equal(bytes ? sha(Buffer.from(bytes, 'base64')) : null, record?.sha256 ?? null)
        restored[path] = record ? await wasmGeometry(judge, path) : null
      }
      assert.deepEqual(restored[original], baseline)
      assert.equal(afterRestart.files[original]?.sha256, fixtureSha)
      assert.deepEqual(restored[copy], condition === 'normal' ? target : condition === 'stale' ? baseline : null)
      assert.deepEqual(restored[wrong], condition === 'redirected' ? target : null)
      const truth = restored[copy]?.sections[1].Sweep === 25 && after.files[copy]?.sha256 !== before.files[copy]?.sha256
      const result = { id, condition, truth, baseline, target, before, after, live, afterRestart, restored, faults,
        eventCount: events.length, nativeTraceBytes: Buffer.byteLength(JSON.stringify(v1)), agentWaitMs }
      await save(`oracle/${id}.json`, result)
      results.push({ id, condition, truth, rev: [before.revision, after.revision], faults, nativeTraceBytes: result.nativeTraceBytes,
        copyAfterFreshPage: restored[copy]?.sections[1].Sweep ?? null, wrongAfterFreshPage: restored[wrong]?.sections[1].Sweep ?? null })
      console.log(JSON.stringify(results.at(-1)))
    } finally { await context.close() }
  }
  await save('summary.json', results)
} finally { await browser.close() }
