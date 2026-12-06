/**
 * Shared Playwright, HTTP, independent WASM reopen oracle, and scripted-provider
 * utilities for the 4 golden WebVSP E2E suites. Zero OpenVSP/backend mocks.
 */
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { existsSync, readdirSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:http'
import { homedir } from 'node:os'
import { join } from 'node:path'
import { setTimeout as delay } from 'node:timers/promises'
import { chromium } from 'playwright-core'

export function resolveChromiumPath() {
  if (process.env.WEBVSP_TEST_CHROMIUM && existsSync(process.env.WEBVSP_TEST_CHROMIUM)) {
    return process.env.WEBVSP_TEST_CHROMIUM
  }
  try {
    const p = chromium.executablePath()
    if (p && existsSync(p)) return p
  } catch { /* fall through */ }
  const cacheDir = join(homedir(), '.cache', 'ms-playwright')
  if (existsSync(cacheDir)) {
    for (const dir of readdirSync(cacheDir).filter(d => d.startsWith('chromium-')).sort().reverse()) {
      for (const rel of ['chrome-linux64/chrome', 'chrome-linux/chrome']) {
        const candidate = join(cacheDir, dir, rel)
        if (existsSync(candidate)) return candidate
      }
    }
  }
  return undefined
}

export async function launchBrowser() {
  const executablePath = resolveChromiumPath()
  return chromium.launch({
    ...(executablePath ? { executablePath } : {}),
    headless: true,
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--enable-unsafe-swiftshader', '--enable-features=SharedArrayBuffer'],
  })
}

export function assertLocalTarget(pageUrl) {
  const u = new URL(pageUrl)
  assert.ok(['127.0.0.1', 'localhost'].includes(u.hostname), `Refusing non-local E2E target: ${pageUrl}`)
  assert.ok(
    process.env.WEBVSP_TEST_PROD === '1' || !['8090', '8765'].includes(u.port),
    `Set WEBVSP_TEST_PROD=1 to target production port ${u.port}`,
  )
}

export async function api(baseUrl, path, opts = {}) {
  const res = await fetch(new URL(path, baseUrl), {
    ...opts,
    headers: { 'Content-Type': 'application/json', ...(opts.headers || {}) },
  })
  const text = await res.text()
  let body
  try { body = JSON.parse(text) } catch { body = text }
  return { ok: res.ok, status: res.status, headers: res.headers, body }
}

export async function apiJson(baseUrl, path, opts = {}) {
  const r = await api(baseUrl, path, opts)
  if (!r.ok) throw new Error(`HTTP ${r.status} on ${path}: ${typeof r.body === 'string' ? r.body : JSON.stringify(r.body)}`)
  return r.body
}

export async function openWebVspPage(context, pageUrl, { query = '?python=1', openAgent = false, agentBase = null } = {}) {
  const page = await context.newPage()
  const pageErrors = []
  page.on('pageerror', err => pageErrors.push(String(err)))
  if (agentBase) {
    await page.addInitScript(base => { localStorage.setItem('webvsp.agent.base', base) }, agentBase)
  }
  const target = new URL(pageUrl)
  if (query) {
    const q = new URLSearchParams(query.replace(/^\?/, ''))
    for (const [k, v] of q.entries()) target.searchParams.set(k, v)
  }
  await page.goto(target.toString(), { waitUntil: 'domcontentloaded' })
  await page.waitForFunction(() => Boolean(window.__webvspEngine && window.__webvspIsolated), null, { timeout: 90_000 })
  if (openAgent) {
    const drawer = page.locator('[data-testid="agent-drawer"]')
    if (!await drawer.isVisible().catch(() => false)) {
      const btn = page.locator('[data-testid="agent-open"], button[title*="Agent"], button[aria-label*="Agent"], [data-testid="toggle-agent"], button:has-text("Agent")').first()
      if (await btn.count()) await btn.click()
    }
    await drawer.waitFor({ state: 'visible', timeout: 30_000 })
    await delay(1500)
  }
  return { page, pageErrors }
}

export async function waitForThreadDone(baseUrl, threadId, timeoutMs = 240_000, onEvent = null) {
  let lastSeq = 0
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    const data = await apiJson(baseUrl, `/api/agent3/threads/${encodeURIComponent(threadId)}`)
    if (onEvent) {
      for (const ev of data.events || []) {
        if (ev.seq > lastSeq) { lastSeq = ev.seq; onEvent(ev) }
      }
    }
    const status = data.thread.status
    const hasReply = (data.events || []).some(e => e.type === 'assistant_message')
    if (
      (hasReply && ['idle', 'completed'].includes(status)) ||
      ['failed', 'cancelled', 'paused', 'waiting_for_user', 'waiting_question', 'waiting_approval'].includes(status)
    ) {
      return data
    }
    await delay(1000)
  }
  throw new Error(`Thread ${threadId} did not finish within ${timeoutMs}ms`)
}

/**
 * Independent closure-free OpenVSP 3.55.0 WASM reopen oracle: loads /wasm/vsp.js
 * in a clean browser tab, opens saved .vsp3 bytes, and reads back native geometry,
 * parameters, CST coefficients, sets, controls, links, and VSPAERO settings.
 */
export async function reopenInFreshWasm(context, origin, b64, { includeLinks = false } = {}) {
  const tab = await context.newPage()
  try {
    await tab.route('**/__native_reopen__', r => r.fulfill({
      body: '<!doctype html>',
      contentType: 'text/html',
      headers: { 'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Embedder-Policy': 'require-corp' },
    }))
    await tab.goto(new URL('/__native_reopen__', origin).toString())
    return await tab.evaluate(async ({ b64, includeLinks }) => {
      const { default: load } = await import('/wasm/vsp.js')
      const vsp = await load({ print: () => {}, printErr: () => {} })
      const pending = new Map()
      let id = 0, ready = false
      const timer = setInterval(() => {
        for (const m of JSON.parse(vsp.take()).out ?? []) {
          if (m.type === 'engine_ready') ready = true
          if (m.t === 'result' && pending.has(m.id)) {
            const p = pending.get(m.id); pending.delete(m.id); clearTimeout(p.timer)
            if (m.ok) p.resolve(m.value); else p.reject(Error(`${p.op}: ${m.error}`))
          }
        }
      }, 8)
      const call = (op, a = '', b = '', n = 0) => new Promise((resolve, reject) => {
        const i = ++id
        const t = setTimeout(() => { pending.delete(i); reject(Error(`Reopen ${op} timeout`)) }, 30_000)
        pending.set(i, { resolve, reject, timer: t, op })
        vsp.call(i, op, a, b, n)
      })
      const readParms = async ids => {
        const rows = []
        for (let i = 0; i < ids.length; i += 64) rows.push(...await Promise.all(ids.slice(i, i + 64).map(x => call('liveParmInfo', x))))
        return rows
      }
      const apiCall = (name, shape, ...args) => call('liveApi', name,
        `${shape}\x1f${args.length};${args.map(v => `${new TextEncoder().encode(String(v)).length}:${v}`).join('')}`)
      try {
        const dl = Date.now() + 20_000
        while (!ready && Date.now() < dl) await new Promise(r => setTimeout(r, 20))
        if (!ready) throw Error('Reopen WASM engine timeout')
        vsp.FS.mkdirTree('/work')
        vsp.FS.writeFile('/work/reopen.vsp3', Uint8Array.from(atob(b64), c => c.charCodeAt(0)))
        const opened = await call('readFile', '/work/reopen.vsp3')
        if (!opened.ok) throw Error('Independent native reopen failed')
        const model = await call('model')
        const geometries = []
        for (const g of model.geoms) {
          const parms = await readParms(await call('geomParmIDs', g.id))
          const airfoils = []
          if (g.type.toLowerCase() === 'wing') {
            for (const [si, surf] of (await call('geomXSecs', g.id)).entries()) {
              for (const [xi, sec] of surf.xsecs.entries()) {
                const shape = await call('liveXSecShape', sec)
                const cst = shape === 13 ? { upper: await apiCall('GetUpperCSTCoefs', 'L', sec), lower: await apiCall('GetLowerCSTCoefs', 'L', sec) } : null
                airfoils.push({ surface_index: si, section_index: xi, shape, ...(cst ? { cst } : {}) })
              }
            }
          }
          geometries.push({
            id: g.id, name: g.name, type: g.type, parent: g.parent,
            parms: Object.fromEntries(parms.filter(p => ['TotalSpan', 'TotalProjectedSpan', 'TotalArea', 'TotalChord', 'Length', 'Diameter', 'NumBlade', 'X_Rel_Location', 'Z_Rel_Location'].includes(p.name)).map(p => [p.name, p.value])),
            airfoils,
          })
        }
        const sets = []
        for (let i = 3; i < await call('liveNumSets'); i++) {
          sets.push({ index: i, name: await call('liveSetName', '', '', i), geometry_ids: (await call('liveGeomSetAtIndex', '', '', i)).sort() })
        }
        const control_groups = []
        for (const cid of await apiCall('GetControlSurfaceGroupIDVec', 'V0')) {
          control_groups.push({ id: cid, name: await apiCall('GetVSPAEROControlGroupNameByID', 'S', cid) })
        }
        const links = []
        if (includeLinks) {
          for (let i = 0; i < await apiCall('GetNumParmLinks', 'I0'); i++) links.push(await apiCall('GetParmLinkID', 'N', i))
        }
        const adv_links = (await apiCall('GetAdvLinkNames', 'V0')).length
        return { geometry_count: geometries.length, geometries, sets, control_groups, links, adv_links }
      } finally {
        clearInterval(timer)
        for (const p of pending.values()) clearTimeout(p.timer)
      }
    }, { b64, includeLinks })
  } finally {
    await tab.close()
  }
}

/** Deterministic local OpenAI-compatible tool scheduler for non-LLM resilience/physics E2Es. */
export async function startScriptedProvider(port = 0) {
  let activePlan = () => null
  const errors = []
  const server = createServer(async (req, res) => {
    try {
      if (req.method === 'GET' && req.url === '/v1/models') {
        res.writeHead(200, { 'Content-Type': 'application/json' })
        return res.end(JSON.stringify({ object: 'list', data: [{ id: 'scripted-e2e', object: 'model' }] }))
      }
      let raw = ''
      for await (const c of req) raw += c
      const { messages = [], stream } = JSON.parse(raw)
      const userIdx = messages.findLastIndex(m => m.role === 'user' && typeof m.content === 'string' && !m.content.includes('<runtime_data>'))
      const receipts = messages.slice(userIdx + 1).filter(m => m.role === 'tool').map(m => {
        try { return JSON.parse(m.content) } catch { return { raw: m.content } }
      })
      const nextCall = activePlan(receipts)
      const msg = nextCall
        ? { role: 'assistant', tool_calls: [{ index: 0, id: `call_${crypto.randomUUID().slice(0, 8)}`, type: 'function', function: { name: nextCall[0], arguments: JSON.stringify(nextCall[1]) } }] }
        : { role: 'assistant', content: 'Scripted E2E turn complete.' }
      const finish_reason = nextCall ? 'tool_calls' : 'stop'
      const common = { id: `cmpl_${crypto.randomUUID().slice(0, 8)}`, created: Math.floor(Date.now() / 1000), model: 'scripted-e2e' }
      if (stream) {
        res.writeHead(200, { 'Content-Type': 'text/event-stream' })
        res.write(`data: ${JSON.stringify({ ...common, object: 'chat.completion.chunk', choices: [{ index: 0, delta: msg, finish_reason: null }] })}\n\n`)
        res.write(`data: ${JSON.stringify({ ...common, object: 'chat.completion.chunk', choices: [{ index: 0, delta: {}, finish_reason }] })}\n\n`)
        res.end('data: [DONE]\n\n')
      } else {
        res.writeHead(200, { 'Content-Type': 'application/json' })
        res.end(JSON.stringify({ ...common, object: 'chat.completion', choices: [{ index: 0, message: msg, finish_reason }] }))
      }
    } catch (err) {
      errors.push(err?.stack || String(err))
      res.writeHead(500).end(String(err))
    }
  })
  await new Promise(resolve => server.listen(port, '0.0.0.0', resolve))
  return {
    port: server.address().port,
    setPlan: fn => { activePlan = fn },
    errors,
    close: () => new Promise(resolve => server.close(resolve)),
  }
}

/** Verify exported .zip review package SHA-256 manifest and extract .vsp3 base64 for independent reopen. */
export function inspectReviewPackageZip(zipBuf, tmpPath = '/tmp/webvsp-e2e-review-package.zip') {
  assert.equal(zipBuf[0], 0x50)
  assert.equal(zipBuf[1], 0x4b)
  writeFileSync(tmpPath, zipBuf)
  const out = execFileSync('python3', ['-c', `
import base64, hashlib, json, zipfile
with zipfile.ZipFile(${JSON.stringify(tmpPath)}) as zf:
    names = zf.namelist()
    assert 'design_review_report.md' in names, names
    assert 'design_review_report.html' in names, names
    assert 'evidence/sha256_manifest.json' in names, names
    html = zf.read('design_review_report.html').decode('utf-8')
    assert '<svg' in html, 'HTML report missing inline SVG'
    manifest = json.loads(zf.read('evidence/sha256_manifest.json').decode('utf-8'))
    verified = 0
    for entry in manifest.get('entries', []):
        ap = entry.get('archive_path')
        if ap:
            assert hashlib.sha256(zf.read(ap)).hexdigest() == entry['sha256'], f'SHA mismatch on {ap}'
            verified += 1
    vsp3 = next((n for n in names if n.endswith('.vsp3')), None)
    assert vsp3, f'No .vsp3 inside zip: {names}'
    raw = zf.read(vsp3)
    print(json.dumps({
        'entries': names, 'verified_files': verified, 'manifest_entries': len(manifest.get('entries', [])),
        'vsp3_path': vsp3, 'vsp3_bytes': len(raw), 'vsp3_b64': base64.b64encode(raw).decode('ascii'),
    }))
`], { encoding: 'utf-8' })
  return JSON.parse(out.trim())
}
