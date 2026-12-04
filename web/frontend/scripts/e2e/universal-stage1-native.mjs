/** Offline native SDK regression. The test owns its server, browser and temporary model. */
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFile, writeFile, readdir, stat } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import { chromium } from 'playwright-core'
import { nativeReopen } from './agent-concept-native-reopen.mjs'

const root = fileURLToPath(new URL('../..', import.meta.url))
const [fixture, output = '/tmp/webvsp-stage1-native.json'] = process.argv.slice(2)
const directory = (await stat(fixture)).isDirectory()
const files = directory ? (await readdir(fixture)).filter(n=>n.startsWith('case')&&n.endsWith('.py')&&(!process.env.WEBVSP_STAGE1_CASE||n.startsWith(process.env.WEBVSP_STAGE1_CASE))).sort().map(n=>fixture+'/'+n) : [fixture]
const common = directory ? await readFile(fixture+'/common.py','utf8') : ''
const reports = []
const served = process.env.WEBVSP_TEST_PAGE
const server = served ? undefined : await createServer({ root, configFile: root + '/vite.config.ts', logLevel: 'error',
  server: { host: '127.0.0.1', port: 0 } })
server?.middlewares.use('/__stage1__', (_req, res) => { res.setHeader('Content-Type', 'text/html'); res.end('<!doctype html><title>Stage 1 native regression</title>') })
await server?.listen()
const origin = (served ?? server.resolvedUrls.local[0]).replace(/\/$/, '')
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM,
  args: ['--no-sandbox', '--disable-dev-shm-usage'] })
const context = await browser.newContext()
const external = []
await context.route('**/*', route => {
  if (new URL(route.request().url()).origin === origin) return route.continue()
  external.push(route.request().url()); return route.abort()
})
await context.route('**/__stage1__', route=>route.fulfill({body:'<!doctype html><title>Independent native oracle</title>',contentType:'text/html',headers:{'Cross-Origin-Opener-Policy':'same-origin','Cross-Origin-Embedder-Policy':'require-corp'}}))
try {
 for (const file of files) {
  const code = common + '\n' + await readFile(file,'utf8')
  const page = await context.newPage()
  await page.goto(origin + (served ? '/?python=1' : '/__stage1__'))
  if (served) await page.waitForFunction(()=>!!window.__webvspIsolated,null,{timeout:90000})
  const built = await page.evaluate(async code => {
    const api = window.__webvspIsolated ?? await import('/src/agent/isolatedSweep.ts')
    const blank = await api.captureBlankDesignBase()
    const result = await api.runIsolatedPython({ bytes: blank.bytes, name: 'stage1' }, code, 'stage1',
      { solver: false, max_solver_launches: 0, timeoutMs: 240000 })
    const inspection = await api.inspectIsolatedDesign({ bytes: result.bytes, name: 'stage1' },
      { include: ['summary'], offset: 0, limit: 20 }, { timeoutMs: 120000 })
    const summaries = {}
    for (const geom of result.geometries) summaries[geom.id] = await api.inspectIsolatedDesign({bytes:result.bytes,name:'stage1'}, {geometry_id:geom.id,include:['summary'],offset:0,limit:20}, {timeoutMs:120000})
    let text = ''; for (const byte of result.bytes) text += String.fromCharCode(byte)
    return { b64: btoa(text), sha256: result.snapshotSha256, stdout: result.stdout, inspection, summaries }
  }, code)
  assert.equal(createHash('sha256').update(Buffer.from(built.b64, 'base64')).digest('hex'), built.sha256)
  let check = {}; try { check = JSON.parse(built.stdout.trim().split('\n').at(-1)) } catch { /* diagnostic fixture */ }
  // Earlier fixtures use metrics.poses for angle/bounds summaries. Only the
  // explicit native joint request contract can authorize pose replay.
  const poseRequests = Object.fromEntries(Object.entries(check.metrics?.poses ?? {})
    .filter(([, row]) => row && typeof row.geom_id === 'string' && row.poses_deg && row.children))
  const oracle = async () => {
    const tab = await context.newPage()
    try {
      await tab.goto(origin + '/__stage1__')
      const sha = await tab.evaluate(async b64 => {
        const data = Uint8Array.from(atob(b64), c => c.charCodeAt(0))
        return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', data))).map(v => v.toString(16).padStart(2, '0')).join('')
      }, built.b64)
      assert.equal(sha, built.sha256)
      return await tab.evaluate(nativeReopen, { b64: built.b64, bounds: true, pose_requests: poseRequests })
    } finally { await tab.close() }
  }
  // Two separately created module lifetimes, independent from the construction Worker.
  const first = await oracle(), second = await oracle()
  const canonical = rows => rows.map(g => ({ id: g.id, type: g.type, parent: g.parent,
    parameters: [...g.native_parameters].sort((a,b) => a.id.localeCompare(b.id)), bounding_boxes: g.bounding_boxes })).sort((a,b) => a.id.localeCompare(b.id))
  assert.deepEqual(canonical(first.geometries), canonical(second.geometries))
  assert.equal(external.length, 0)
  if (check.expected) for (const expected of check.expected) {
    const actual = first.geometries.find(g=>g.id===expected.geom_id)
    assert.ok(actual, expected.geom_id)
    assert.equal(actual.type, expected.type)
    assert.equal(actual.parent || 'NONE', expected.parent || 'NONE')
    assert.deepEqual(actual.bounding_boxes, expected.bounding_boxes)
    for (const parameter of expected.parameters) {
      const native = actual.native_parameters.find(p=>p.id===parameter.id)
      assert.ok(native,parameter.id)
      assert.ok(Math.abs(native.value-parameter.value)<=1e-8*Math.max(1,Math.abs(parameter.value)), parameter.name)
    }
    if (expected.sections?.length && actual.type.toUpperCase()!=='WING') assert.deepEqual(actual.xsecs, expected.sections)
    if (actual.type.toUpperCase()==='WING') {
      assert.deepEqual(actual.airfoils.map(a=>a.shape), expected.sections.map(s=>s.shape))
      const cst=actual.airfoils.find(a=>a.shape===13)
      if(cst) assert.deepEqual(cst.cst_coefficients,{upper:[.1,.15,.1],lower:[-.1,-.15,-.1]})
    }
    const summary = built.summaries[actual.id]
    assert.ok(summary.semantic_summary, 'Missing native summary for '+actual.type)
    assert.ok(!summary.missing?.includes('semantic_summary'), actual.type)
    const semantics = summary.semantic_summary
    if (actual.engine_faces) assert.deepEqual(semantics.engine_faces, actual.engine_faces)
    if (actual.bogies) {
      assert.equal(semantics.dimensions.bogie_count, actual.bogies.length)
      for (const bogie of semantics.bogies) {
        const native=actual.bogies.find(b=>b.id===bogie.id)
        assert.ok(native,bogie.id)
        for(const [key,value] of Object.entries(bogie.parameters)) assert.equal(value,native.parameters.find(p=>p.name===key).value)
      }
    }
    for(const [key,value] of Object.entries(semantics.dimensions)) {
      if(key==='sigma_geom') {
        const val=n=>actual.native_parameters.find(p=>p.name===n&&p.group==='Design').value
        assert.ok(Math.abs(value-val('Ae')/val('Amin'))<1e-8)
      } else if(key!=='bogie_count'&&key!=='Width'&&key!=='Height') {
        const original=actual.native_parameters.find(p=>p.name===key)
        assert.ok(original,key+' summary has no native parameter')
        assert.ok(Math.abs(value-original.value)<=1e-8*Math.max(1,Math.abs(original.value)),key)
      }
    }
  }
  if(check.metrics?.actuator_disk) {
    const disk=first.actuator_disks.find(d=>d.id===check.metrics.actuator_disk.disk_id)
    assert.ok(disk,'Frozen actuator disk ID differs')
    for(const [name,value]of Object.entries(check.metrics.actuator_disk)) if(name!=='disk_id') assert.equal(disk.parameters.find(p=>p.name===name).value,value)
  }
  reports.push({file, ...built, check, first, second, external_requests:[...external]})
  await writeFile(output,JSON.stringify(reports,null,2))
  await page.close()
  console.log('CASE',file,JSON.stringify(check.metrics ?? {}))
  console.log('PASS independently reopened', first.geometry_count, 'native geometries; SHA', built.sha256)
 }
} finally { await context.close(); await browser.close(); await server?.close() }
