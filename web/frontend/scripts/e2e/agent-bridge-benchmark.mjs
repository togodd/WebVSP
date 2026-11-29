// Use an already-running local Vite dev server and its existing WASM; no agent backend or LLM.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { stat } from 'node:fs/promises'
import { basename, resolve } from 'node:path'
import { performance } from 'node:perf_hooks'
import { fileURLToPath } from 'node:url'
import { parseArgs } from 'node:util'

const FIXTURE = fileURLToPath(new URL('../../../../src/test/py/tests/wing.vsp3', import.meta.url))
const FIXTURE_VALUES = { TotalSpan: 40, TotalArea: 78, TotalChord: 2.2, TotalProjectedSpan: 39.96194698091745, TotalAR: 20.47381033981612 }
const STATION_NAMES = ['Sweep', 'Sweep_Location']
const PROJECT = 'agent-bridge-benchmark'
const RUN = 'run_1234567890abcdef'
const BRIDGE_METRICS = ['browser_queue_ms', 'browser_execute_ms', 'native_jobs', 'native_wait_ms']
const METRICS = ['caller_ms', 'request_bytes', 'response_bytes', ...BRIDGE_METRICS]

const HELP = `Usage: node scripts/e2e/agent-bridge-benchmark.mjs [options]  (from web/frontend)
  --page URL                 Local Vite dev URL (WEBVSP_TEST_PAGE or http://127.0.0.1:5173/)
  --model PATH               Local .vsp3 (default: checked-in two-panel wing.vsp3)
  --geometry NAME            Exact geometry name (default: first wing, or first geometry)
  --parameters A,B,...       Native names for geometry_inspect (default: wing totals, or Scale)
  --station                  Also inspect Sweep and Sweep_Location at the outer wing station
  --station-id ID            Use this native station ID instead (implies --station)
  --iterations N             Timed warm requests per operation (default: 20)
  --warmup N                 Extra discarded requests per operation after the first (default: 2)
  --timeout-ms N             Per-step timeout (default: 90000)
  --verify-lifecycle         Exercise queued write cancellation/expiry in this disposable tab
  --batched                  Require the V1 route and exactly one native job per geometry query
  --json                     Print machine-readable timings and counts
  --help                     Show this help
Set WEBVSP_TEST_CHROMIUM if Chromium is not in Playwright's local browser cache. No browser or WASM is downloaded.
Custom parameter values are checked for scope, finiteness and stability; the default wing also has known-value checks.`

function options(argv) {
  const { values } = parseArgs({ args: argv, options: {
    page: { type: 'string' }, model: { type: 'string' }, geometry: { type: 'string' },
    parameters: { type: 'string' }, station: { type: 'boolean' }, 'station-id': { type: 'string' },
    iterations: { type: 'string' }, warmup: { type: 'string' }, 'timeout-ms': { type: 'string' },
    json: { type: 'boolean' }, help: { type: 'boolean' }, 'verify-lifecycle': { type: 'boolean' }, batched: { type: 'boolean' },
  } })
  if (values.help) return { help: true }
  const page = new URL(values.page ?? process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5173/')
  assert.ok(['http:', 'https:'].includes(page.protocol) && ['localhost', '127.0.0.1', '[::1]'].includes(page.hostname) && page.port !== '8090',
    '--page must be a loopback Vite dev URL (not port 8090)')
  const model = values.model === undefined ? FIXTURE : resolve(values.model)
  assert.match(model, /\.vsp3$/i, '--model must be a .vsp3 file')
  const integer = (key, fallback, min) => {
    const text = values[key] ?? String(fallback)
    const n = Number(text)
    assert.ok(/^\d+$/.test(text) && Number.isSafeInteger(n) && n >= min && n <= 2_147_483_647,
      `--${key} must be an integer >= ${min} and <= 2147483647`)
    return n
  }
  const parameters = values.parameters?.split(',').map(name => name.trim())
  if (parameters) assert.ok(parameters.length <= 32 && parameters.every(Boolean) &&
    new Set(parameters.map(name => name.toLowerCase())).size === parameters.length,
  '--parameters must contain 1–32 distinct, nonempty names')
  assert.ok(values['station-id'] !== '' && values.geometry !== '', 'Geometry and station IDs/names must not be empty')
  return {
    page, model, geometryName: values.geometry, parameters, station: values.station || !!values['station-id'],
    stationId: values['station-id'], iterations: integer('iterations', 20, 1), warmup: integer('warmup', 2, 0),
    timeout: integer('timeout-ms', 90_000, 1), json: values.json, lifecycle: values['verify-lifecycle'], batched: values.batched,
  }
}

async function within(promise, timeout, label) {
  let timer
  try {
    return await Promise.race([promise, new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error(`${label} timed out after ${timeout} ms`)), timeout)
    })])
  } finally { clearTimeout(timer) }
}

async function fakeHost(page, timeout) {
  let connection, session, serial = 0
  let bind
  const bound = new Promise(resolve => { bind = resolve })
  const pending = new Map()
  await page.routeWebSocket('**/ws/host', socket => {
    // Deliberately do not connectToServer(): Playwright is the entire host.
    socket.onMessage(raw => {
      const received = performance.now()
      let reply
      try { reply = JSON.parse(String(raw)) } catch { return }
      if (reply.type === 'hello') {
        if (reply.runtime?.engine !== 'webvsp' || typeof reply.session_id !== 'string' || !reply.session_id) return
        connection = socket
        session = reply.session_id
        socket.send(JSON.stringify({ type: 'welcome' }))
        bind(session)
      } else if (pending.has(reply.id)) {
        pending.get(reply.id)({ reply, received, responseBytes: Buffer.byteLength(raw) })
      }
    })
    socket.onClose(() => { if (connection === socket) connection = undefined })
  })
  return {
    ready: () => within(bound, timeout, 'Browser bridge hello'),
    async call(api, args = {}, targetOverride = {}, { expiresAt, cancel = false } = {}) {
      assert.ok(connection && session, 'Browser bridge is not connected')
      const id = `bench-${++serial}`
      const request = JSON.stringify({ id, api: api.startsWith('agent_') ? api : `engineering_${api}`,
        measure_bridge: true, expires_at_ms: expiresAt, args: { ...args,
        __target: { session_id: session, project_id: PROJECT, run_id: RUN, ...targetOverride },
      } })
      let start
      const response = new Promise(resolve => {
        pending.set(id, resolve)
        start = performance.now()
        connection.send(request)
        if (cancel) connection.send(JSON.stringify({ type: 'cancel', id }))
      })
      try {
        const { reply, received, responseBytes } = await within(response, timeout, api)
        assert.equal(reply.ok, true, `${api} WebSocket error: ${JSON.stringify(reply.error ?? reply)}`)
        const value = reply.value
        assert.ok(value && typeof value === 'object' && !Array.isArray(value), `${api} returned no object value`)
        const metrics = { caller_ms: received - start, request_bytes: Buffer.byteLength(request), response_bytes: responseBytes }
        for (const key of BRIDGE_METRICS) {
          const amount = reply.bridge_metrics?.[key]
          if (typeof amount === 'number' && Number.isFinite(amount) && amount >= 0) metrics[key] = amount
        }
        return { value, metrics }
      } finally { pending.delete(id) }
    },
  }
}

function checked(api, value) {
  assert.notEqual(value.ok, false, `${api}: ${value.code ?? 'failed'}: ${value.message ?? ''}`)
}

function checkContext(value, session) {
  assert.equal(value.identity?.sessionId, session, 'Reply model identity did not match the bound browser session')
  assert.match(value.identity.modelEpoch, /^(0|[1-9]\d*)$/, 'Invalid model epoch')
  assert.equal(value.context?.sessionId, session, 'Reply context did not match the bound browser session')
  assert.ok(Number.isFinite(value.context.engineRevision) && value.context.engineRevision >= 0, 'Invalid engine revision')
  assert.ok(value.context.engineVersion, 'Missing engine version')
}

function checkModel(value, session, fileName) {
  checked('model_inspect', value)
  checkContext(value, session)
  assert.equal(value.fileName.split(/[\\/]/).at(-1), fileName, 'model_inspect returned the wrong file')
  assert.ok(Array.isArray(value.geometries) && value.geometries.length > 0, 'Model has no geometry')
  const ids = value.geometries.map(part => part.id)
  assert.ok(ids.every(id => typeof id === 'string' && id) && new Set(ids).size === ids.length, 'Invalid geometry IDs')
}

function checkGeometry(value, model, geometry, names, sectionId) {
  checked('geometry_inspect', value)
  checkContext(value, model.identity.sessionId)
  assert.deepEqual(value.identity, model.identity, 'geometry_inspect returned a different model identity')
  assert.deepEqual(value.geometry, geometry, 'geometry_inspect returned a different geometry')
  assert.ok(Array.isArray(value.sections) && Array.isArray(value.parameters), 'Missing sections or parameters')
  const stations = value.sections.flatMap(surface => {
    assert.ok(surface.id && Array.isArray(surface.xsecs), 'Invalid XSec surface')
    return surface.xsecs
  })
  assert.ok(stations.every(id => typeof id === 'string' && id) && new Set(stations).size === stations.length, 'Invalid station IDs')
  if (sectionId) assert.ok(stations.includes(sectionId), 'Station does not belong to the inspected geometry')
  const requested = new Set(names.map(name => name.toLowerCase()))
  const found = new Set()
  const ids = new Set()
  for (const parameter of value.parameters) {
    const name = parameter.name.toLowerCase()
    assert.ok(requested.has(name), `Unexpected parameter ${parameter.name}`)
    assert.ok(parameter.id && !ids.has(parameter.id), `Missing or duplicate parameter ID for ${parameter.name}`)
    assert.ok(Number.isFinite(parameter.value), `Non-finite value for ${parameter.name}`)
    if (sectionId) assert.equal(parameter.container, sectionId, `${parameter.name} is not scoped to the requested station`)
    ids.add(parameter.id)
    found.add(name)
  }
  const missing = names.filter(name => !found.has(name.toLowerCase()))
  assert.deepEqual(missing, [], `Missing named parameters: ${missing.join(', ')} (bridge diagnostics: ${JSON.stringify(value.missing)})`)
  return value.parameters.map(({ id, name, container, value }) => ({ id, name, container, value })).sort((a, b) => a.id.localeCompare(b.id))
}

function checkFixture(parameters, expected, owner) {
  for (const { name, value, container } of parameters) {
    if (!Object.hasOwn(expected, name)) continue
    assert.equal(container, owner, `${name} is not owned by the expected fixture geometry/station`)
    assert.ok(Math.abs(value - expected[name]) <= 1e-6, `${name}: expected ${expected[name]}, got ${value}`)
  }
}

function summarize(samples) {
  return Object.fromEntries(METRICS.map(key => {
    const values = samples.map(sample => sample[key]).filter(Number.isFinite).sort((a, b) => a - b)
    const count = values.length
    const median = count ? (values[Math.floor((count - 1) / 2)] + values[Math.floor(count / 2)]) / 2 : null
    return [key, { count, median, p95: count ? values[Math.ceil(count * 0.95) - 1] : null }]
  }))
}

async function benchmark(config) {
  const { page: url, timeout } = config
  const modelFile = await stat(config.model)
  assert.ok(modelFile.isFile(), '--model must be a regular file')
  const fileName = basename(config.model)
  const fixtureUrl = new URL('/__agent_bridge_benchmark__.vsp3', url)
  const { chromium } = await import('playwright-core')
  const browser = await chromium.launch({ timeout, executablePath: process.env.WEBVSP_TEST_CHROMIUM,
    args: ['--no-sandbox', '--enable-unsafe-swiftshader', '--disable-background-networking'] })
  try {
    const page = await browser.newPage({ serviceWorkers: 'block' })
    page.setDefaultTimeout(timeout)
    // The model is served to only this tab by Playwright. Abort external page requests,
    // including redirects, and leave the Agent drawer closed (no backend HTTP calls).
    await page.route('**/*', route => {
      const requested = new URL(route.request().url())
      if (requested.href === fixtureUrl.href) return route.fulfill({ path: config.model, contentType: 'application/octet-stream' })
      return requested.origin === url.origin ? route.continue() : route.abort()
    })
    await page.addInitScript(project => {
      localStorage.setItem('webvsp.agent.project', project)
      localStorage.setItem('webvsp.agent.base', location.origin)
    }, PROJECT)
    const host = await fakeHost(page, timeout)
    const readyStart = performance.now()
    await page.goto(url.href, { waitUntil: 'domcontentloaded' })
    await page.waitForSelector('.topbar[data-ready="1"]')
    const pageReady = performance.now() - readyStart
    const session = await host.ready()
    const bridgeReady = performance.now() - readyStart

    const stageStart = performance.now()
    const path = await within(page.evaluate(async ({ base, source, file }) => {
      const { putEngineFile } = await import(new URL('/src/api/wasmEngine.ts', base).href)
      const response = await fetch(source)
      if (!response.ok) throw new Error(`Unable to stage ${file}: HTTP ${response.status}`)
      return putEngineFile(file, new Uint8Array(await response.arrayBuffer()))
    }, { base: url.href, source: fixtureUrl.href, file: fileName }), timeout, 'Model stage')
    const modelStage = performance.now() - stageStart
    // Use the page's normal open path, without making an untimed engineering model read first.
    const openStart = performance.now()
    await within(page.evaluate(async ({ base, path }) => {
      const { openWorkspaceModel } = await import(new URL('/src/api/openWorkspaceModel.ts', base).href)
      await openWorkspaceModel(path)
    }, { base: url.href, path }), timeout, 'Model open')
    const modelOpen = performance.now() - openStart

    const firstModel = await host.call('model_inspect')
    const model = firstModel.value
    checkModel(model, session, fileName)
    const isWing = part => part.type.toLowerCase() === 'wing'
    const matches = config.geometryName === undefined ? [model.geometries.find(isWing) ?? model.geometries[0]] :
      model.geometries.filter(part => part.name === config.geometryName)
    assert.equal(matches.length, 1, '--geometry must select exactly one geometry by name')
    const geometry = matches[0]
    const fixture = config.model === FIXTURE
    if (fixture) {
      assert.equal(model.geometries.length, 1, 'Expected one geometry in the fixture')
      assert.ok(geometry.name === 'Wing' && isWing(geometry), 'Expected the fixture wing')
    }
    const names = config.parameters ?? (isWing(geometry) ? Object.keys(FIXTURE_VALUES) : ['Scale'])
    const modelRef = identity => `model_${createHash('sha256')
      .update(`[${[PROJECT, identity.sessionId, identity.modelEpoch].map(item => JSON.stringify(item)).join(', ')}]`).digest('hex')}`
    const geometryApi = config.batched ? 'geometry_inspect_v1' : 'geometry_inspect'
    const scope = config.batched ? { model_ref: modelRef(model.identity) } : { identity: model.identity }
    const geometryArgs = { ...scope, geometry_id: geometry.id, include: ['parameters', 'sections'], parameter_names: names }
    const firstGeometry = await host.call(geometryApi, geometryArgs)
    const geometryValues = checkGeometry(firstGeometry.value, model, geometry, names)
    if (fixture) checkFixture(geometryValues, FIXTURE_VALUES, geometry.id)
    const ops = [
      { label: 'model_inspect', api: 'model_inspect', first: firstModel, validate: value => {
        checkModel(value, session, fileName)
        assert.deepEqual(value.identity, model.identity)
        assert.deepEqual(value.geometries, model.geometries)
      } },
      { label: 'geometry_inspect', api: geometryApi, args: geometryArgs, first: firstGeometry, validate: value => {
        assert.deepEqual(checkGeometry(value, model, geometry, names), geometryValues)
        assert.deepEqual(value.sections, firstGeometry.value.sections)
      } },
    ]
    let stationId, stationValues
    if (config.station) {
      assert.ok(isWing(geometry), '--station requires a wing geometry')
      const stations = firstGeometry.value.sections[0]?.xsecs ?? []
      const stationIndex = config.stationId ? stations.indexOf(config.stationId) : stations.length - 1
      assert.ok(stationIndex >= 0, `No matching wing station. Available station IDs: ${stations.join(', ')}`)
      stationId = stations[stationIndex]
      const args = { ...geometryArgs, section_id: stationId, parameter_names: STATION_NAMES }
      const first = await host.call(geometryApi, args)
      stationValues = checkGeometry(first.value, model, geometry, STATION_NAMES, stationId)
      if (fixture) checkFixture(stationValues, { Sweep: [0, 5, 15][stationIndex], Sweep_Location: 0 }, stationId)
      ops.push({ label: 'geometry_inspect (station)', api: geometryApi, args, first, validate: value => {
        assert.deepEqual(checkGeometry(value, model, geometry, STATION_NAMES, stationId), stationValues)
      } })
    }
    const samples = ops.map(() => [])
    // Interleave operations in a fixed order, with exactly one in flight; validate
    // every result outside the caller timing. No setup/first/warm-up samples in warm stats.
    for (let i = 0; i < config.warmup + config.iterations; i++) {
      for (const [index, op] of ops.entries()) {
        const { value, metrics } = await host.call(op.api, op.args)
        op.validate(value)
        if (config.batched && op.api === geometryApi) assert.equal(metrics.native_jobs, 1, `${op.label} did not use exactly one native job`)
        if (i >= config.warmup) samples[index].push(metrics)
      }
    }
    const wrongProject = await host.call('model_inspect', {}, { project_id: `${PROJECT}-wrong` })
    assert.equal(wrongProject.value.ok, false)
    assert.equal(wrongProject.value.code, 'WORKSPACE_MISMATCH')
    const wrongEpoch = model.identity.modelEpoch === '0' ? '1' : '0'
    const wrongIdentity = { ...model.identity, modelEpoch: wrongEpoch }
    const stale = await host.call(geometryApi, { ...geometryArgs,
      ...(config.batched ? { model_ref: modelRef(wrongIdentity) } : { identity: wrongIdentity }) })
    assert.equal(stale.value.ok, false)
    assert.equal(stale.value.code, 'STALE_MODEL')

    if (config.batched && fixture) {
      const query = async (args, expectedCode) => {
        const result = await host.call(geometryApi, { ...scope, geometry_id: geometry.id, include: ['parameters'], ...args })
        assert.equal(result.metrics.native_jobs, 1)
        if (expectedCode) {
          assert.equal(result.value.ok, false)
          assert.equal(result.value.code, expectedCode)
        } else checked(geometryApi, result.value)
        return result.value
      }
      const duplicate = await query({ parameter_names: ['Sweep', 'TotalArea', 'NoSuchNativeParameter'] })
      assert.deepEqual(duplicate.parameters.filter(p => p.name === 'Sweep').map(p => p.value).sort((a, b) => a - b), [0, 5, 15])
      assert.equal(duplicate.parameters.find(p => p.name === 'TotalArea')?.value, 78)
      assert.ok(duplicate.ambiguous_parameter_names?.some(name => name.toLowerCase() === 'sweep'))
      assert.deepEqual(duplicate.unmatched_parameters?.map(name => name.toLowerCase()), ['nosuchnativeparameter'])
      const xyz = await query({ section: { surface_index: 0, section_index: 2 }, parameter_query: 'sweep' })
      assert.equal(xyz.section_id, firstGeometry.value.sections[0].xsecs[2])
      assert.equal(xyz.parameters.find(p => p.name === 'Sweep')?.value, 15)
      await query({ section_id: firstGeometry.value.sections[0].id }, 'CROSS_SECTION_NOT_FOUND')
      await query({ section: { surface_index: 0, section_index: 999 } }, 'CROSS_SECTION_NOT_FOUND')
      const [outerSweep] = xyz.parameters.filter(p => p.name === 'Sweep')
      const root = await query({ section: { surface_index: 0, section_index: 0 }, parameter_refs: [outerSweep.id] })
      assert.deepEqual(root.parameters, [], 'An out-of-scope parameter ID must not be read')
      const sizes = await query({ include: ['dimensions'], parameter_names: ['NoSuchNativeParameter'] })
      assert.equal(sizes.dimensions.find(p => p.name === 'TotalArea')?.value, 78)
    }

    if (config.lifecycle) {
      // For deterministic queuing keep the old multi-job read as the blocker.
      const { model_ref: _modelRef, ...legacyArgs } = geometryArgs
      const blocker = host.call('geometry_inspect', { ...legacyArgs, identity: model.identity })
      const expiredPath = 'bridge-expired.txt', cancelledPath = 'bridge-cancelled.txt'
      const [read, expired, cancelled] = await Promise.all([
        blocker,
        host.call('agent_workspace_write_text', { path: expiredPath, text: 'must not write', mode: 'create' }, {},
          { expiresAt: Date.now() - 1000 }),
        host.call('agent_workspace_write_text', { path: cancelledPath, text: 'must not write', mode: 'create' }, {},
          { cancel: true }),
      ])
      checkGeometry(read.value, model, geometry, names)
      for (const [result, code] of [[expired, 'HOST_TIMEOUT'], [cancelled, 'CANCELLED']]) {
        assert.equal(result.value.code, code)
        assert.equal(result.value.effect_state, 'no_change')
        assert.equal(result.metrics.browser_execute_ms, undefined, 'Rejected handler must not start')
      }
      const leftovers = await page.evaluate(async ({ base, paths }) => {
        const { workspaceEngineFs } = await import(new URL('/src/api/wasmEngine.ts', base).href)
        const fs = await workspaceEngineFs()
        return paths.filter(path => fs.analyzePath(`/work/${path}`).exists)
      }, { base: url.href, paths: [expiredPath, cancelledPath] })
      assert.deepEqual(leftovers, [], 'Rejected writes must not create files in the disposable workspace')
    }

    return {
      ...(config.lifecycle ? { lifecycle: { expired_write: 'HOST_TIMEOUT', cancelled_write: 'CANCELLED', files_created: 0 } } : {}),
      page: url.href, browser: browser.version(), engine: model.context.engineVersion,
      model: config.model, model_bytes: modelFile.size, geometry_count: model.geometries.length, geometry: geometry.name,
      station_id: stationId, parameter_values: geometryValues, station_values: stationValues,
      startup_ms: { page_ready: pageReady, bridge_ready: bridgeReady, model_stage: modelStage, model_open: modelOpen },
      operations: ops.map((op, i) => ({ operation: op.label, first: op.first.metrics, warmup_count: config.warmup,
        warm_count: samples[i].length, warm: summarize(samples[i]) })),
    }
  } finally { await browser.close() }
}

function print(report) {
  const fixed = value => value == null ? 'n/a' : value.toFixed(2)
  console.log(`${report.model} (${report.model_bytes} bytes, ${report.geometry_count} geometries) | ${report.geometry} | ${report.engine} | Chromium ${report.browser}`)
  console.log(`${report.page} | ${Object.entries(report.startup_ms).map(([key, ms]) => `${key}: ${fixed(ms)} ms`).join(' | ')}`)
  console.log(`Geometry parameters: ${report.parameter_values.map(({ name, value }) => `${name}=${value}`).join(', ')}`)
  if (report.station_id) console.log(`Station ${report.station_id}: ${report.station_values.map(({ name, value }) => `${name}=${value}`).join(', ')}`)
  for (const { operation, first, warmup_count, warm_count, warm } of report.operations) {
    console.log(`\n${operation} (1 first call, ${warmup_count} discarded warm-up, ${warm_count} timed warm calls)`)
    console.table(METRICS.map(metric => ({ metric, first: fixed(first[metric]), warm_n: warm[metric].count,
      warm_median: fixed(warm[metric].median), warm_p95: fixed(warm[metric].p95) })))
  }
  console.log('PASS: bound model, geometry, and requested values validated; wrong project/stale model rejected.')
  if (report.lifecycle) console.log('PASS: expired and cancelled queued writes never started and created no workspace files.')
}

try {
  const config = options(process.argv.slice(2))
  if (config.help) console.log(HELP)
  else {
    const report = await benchmark(config)
    if (config.json) console.log(JSON.stringify(report, null, 2))
    else print(report)
  }
} catch (error) {
  console.error('Agent bridge benchmark failed:', error)
  process.exitCode = 1
}
