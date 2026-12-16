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

export async function openWebVspPage(context, pageUrl, { query = '?python=1', openAgent = false, agentBase = null, projectId = null } = {}) {
  const page = await context.newPage()
  const pageErrors = []
  page.on('pageerror', err => pageErrors.push(String(err)))
  if (agentBase) {
    await page.addInitScript(base => { localStorage.setItem('webvsp.agent.base', base) }, agentBase)
  }
  if (projectId) {
    await page.addInitScript(pid => {
      localStorage.setItem('webvsp.agent.project', pid)
      localStorage.removeItem('webvsp.agent3.thread')
    }, projectId)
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
      const btn = page.locator('[data-testid="agent-open"], button[title*="Agent"], button[aria-label*="Agent"], button:has-text("Agent")').first()
      await btn.click({ timeout: 30_000 })
    }
    await drawer.waitFor({ state: 'visible', timeout: 30_000 })
    await delay(1500)
  }
  return { page, pageErrors }
}

export async function waitForThreadDone(
  baseUrl,
  threadId,
  timeoutMs = 240_000,
  onEvent = null,
  { afterEvents = 0, ignoreWaiting = false } = {},
) {
  let lastSeq = 0
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    const data = await apiJson(baseUrl, `/api/agent3/threads/${encodeURIComponent(threadId)}`)
    const events = data.events || []
    if (onEvent) {
      for (const ev of events) {
        if (ev.seq > lastSeq) { lastSeq = ev.seq; onEvent(ev) }
      }
    }
    const status = data.thread.status
    const newEvents = afterEvents > 0 ? events.slice(afterEvents) : events
    const hasReply = newEvents.some(e => e.type === 'assistant_message')
    const terminalStatuses = ignoreWaiting
      ? ['failed', 'paused']
      : ['failed', 'paused', 'waiting_question', 'waiting_approval']
    if (
      (hasReply && status === 'idle') ||
      (newEvents.length > 0 && terminalStatuses.includes(status)) ||
      (afterEvents === 0 && terminalStatuses.includes(status))
    ) {
      return data
    }
    await delay(500)
  }
  throw new Error(`Thread ${threadId} did not finish within ${timeoutMs}ms`)
}

/**
 * Independent closure-free OpenVSP 3.55.0 WASM reopen oracle: loads /wasm/vsp.js
 * in a clean browser tab, opens saved .vsp3 bytes, and reads back native geometry,
 * parameters, CST coefficients, sets, controls, links, VarPresets, Modes, and mass flags.
 */
export async function reopenInFreshWasm(
  context,
  origin,
  b64,
  { includeLinks = false, includeConfig = false, includePodCenterlineEndpoints = false, extraParmNames = [] } = {},
) {
  const tab = await context.newPage()
  try {
    await tab.route('**/__native_reopen__', r => r.fulfill({
      body: '<!doctype html>',
      contentType: 'text/html',
      headers: { 'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Embedder-Policy': 'require-corp' },
    }))
    await tab.goto(new URL('/__native_reopen__', origin).toString())
    return await tab.evaluate(async ({ b64, includeLinks, includeConfig, includePodCenterlineEndpoints, extraParmNames }) => {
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
        const wantedParms = new Set([
          'TotalSpan', 'TotalProjectedSpan', 'TotalArea', 'TotalChord', 'Length', 'Diameter',
          'NumBlade', 'X_Rel_Location', 'Y_Rel_Location', 'Z_Rel_Location',
          ...(extraParmNames || []),
        ])
        const geometries = []
        let conformalCount = 0
        let storedMassCount = 0
        for (const g of model.geoms) {
          if (/conformal/i.test(g.type)) conformalCount++
          const parms = await readParms(await call('geomParmIDs', g.id))
          if (parms.some(p => (p.name === 'PointMass' || p.name === 'Mass_Area' || p.name === 'Density') && Number(p.value) > 0)) {
            storedMassCount++
          }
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
          const centerline_endpoints = includePodCenterlineEndpoints && g.type.toLowerCase() === 'pod' ? {
            start: await call('liveCompPnt01', g.id, '0,0', 0),
            end: await call('liveCompPnt01', g.id, '0,0', 1),
          } : undefined
          geometries.push({
            id: g.id, name: g.name, type: g.type, parent: g.parent,
            parms: Object.fromEntries(parms.filter(p => wantedParms.has(p.name)).map(p => [p.name, p.value])),
            airfoils,
            ...(centerline_endpoints ? { centerline_endpoints } : {}),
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
        const advLinkNames = await apiCall('GetAdvLinkNames', 'V0')
        const out = {
          geometry_count: geometries.length,
          geometries,
          sets,
          control_groups,
          links,
          adv_links: advLinkNames.length,
        }
        if (includeConfig) {
          const adv_link_details = []
          for (let idx = 0; idx < advLinkNames.length; idx++) {
            const [inNames, inParms, outNames, outParms, code] = await Promise.all([
              apiCall('GetAdvLinkInputNames', 'Vi', idx),
              apiCall('GetAdvLinkInputParms', 'Vi', idx),
              apiCall('GetAdvLinkOutputNames', 'Vi', idx),
              apiCall('GetAdvLinkOutputParms', 'Vi', idx),
              apiCall('GetAdvLinkCode', 'N', idx),
            ])
            const readEntries = async (vNames, pIds) => Promise.all(vNames.map(async (v, k) => {
              const pid = pIds[k]
              const info = pid ? await call('liveParmInfo', pid).catch(() => null) : null
              const cname = info?.container ? await apiCall('GetContainerName', 'S', info.container).catch(() => '') : ''
              return { var: v, parm_id: pid, parm_name: info?.name ?? '', container_name: cname, value: info?.value ?? null }
            }))
            adv_link_details.push({
              index: idx,
              name: advLinkNames[idx],
              code: String(code || '').trim(),
              inputs: await readEntries(inNames, inParms),
              outputs: await readEntries(outNames, outParms),
            })
          }
          const var_presets = []
          for (const gid of await apiCall('GetVarPresetGroups', 'V0')) {
            const gname = await apiCall('GetGroupName', 'S', gid)
            const sids = await apiCall('GetVarPresetSettings', 'Vs', gid)
            const settings = await Promise.all(sids.map(async sid => ({ id: sid, name: await apiCall('GetSettingName', 'S', sid) })))
            var_presets.push({ id: gid, name: gname, settings })
          }
          const modes = []
          for (const mid of await apiCall('GetAllModes', 'V0')) {
            const mname = await apiCall('GetModeName', 'S', mid)
            const mpids = await apiCall('FindContainerParmIDs', 'Vs', mid).catch(() => [])
            const mparms = mpids.length ? await readParms(mpids) : []
            const normal = mparms.find(p => p.name === 'NormalSet')?.value ?? -1
            const degen = mparms.find(p => p.name === 'DegenSet')?.value ?? -1
            modes.push({ id: mid, name: mname, normal_set: Math.round(normal), degen_set: Math.round(degen) })
          }
          Object.assign(out, {
            adv_link_details,
            var_presets,
            modes,
            conformal_count: conformalCount,
            stored_mass_count: storedMassCount,
          })
        }
        return out
      } finally {
        clearInterval(timer)
        for (const p of pending.values()) clearTimeout(p.timer)
      }
    }, { b64, includeLinks, includeConfig, includePodCenterlineEndpoints, extraParmNames })
  } finally {
    await tab.close()
  }
}

/**
 * Deterministic local OpenAI-compatible tool & streaming scheduler for non-LLM resilience/contract E2Es.
 *
 * Plan return forms (100% backward compatible):
 *  - [toolName, args]                 -> single tool call
 *  - null                             -> default text completion
 *  - { httpStatus, body? }            -> inject HTTP error (e.g. 500/429)
 *  - { toolCalls?, content?, reasoning?, delayMs?, hangMs? }
 *      -> chunked SSE streaming with reasoning_content, concurrent tool calls, and optional mid-stream pause
 */
export async function startScriptedProvider(port = 0) {
  let activePlan = () => null
  const errors = []
  const requests = []

  const sleepAbortable = (ms, res) => new Promise(resolve => {
    if (!ms || ms <= 0 || res.destroyed || res.writableEnded) return resolve()
    const t = setTimeout(() => { res.off('close', onClose); resolve() }, ms)
    const onClose = () => { clearTimeout(t); resolve() }
    res.once('close', onClose)
  })

  const toChunks = val => (Array.isArray(val) ? val : typeof val === 'string' && val ? [val] : [])

  const normalizeDirective = raw => {
    if (raw === null || raw === undefined) {
      return { content: ['Scripted E2E turn complete.'], toolCalls: [], reasoning: [] }
    }
    if (Array.isArray(raw)) {
      return { content: [], reasoning: [], toolCalls: [{ name: raw[0], args: raw[1] }] }
    }
    if (typeof raw === 'object') {
      if (typeof raw.httpStatus === 'number') return raw
      const toolCalls = (raw.toolCalls || []).map(tc =>
        Array.isArray(tc) ? { name: tc[0], args: tc[1] } : tc,
      )
      return {
        content: toChunks(raw.content),
        reasoning: toChunks(raw.reasoning),
        toolCalls,
        delayMs: Number(raw.delayMs || 0),
        hangMs: Number(raw.hangMs || 0),
        usage: raw.usage || null,
      }
    }
    return { content: [String(raw)], toolCalls: [], reasoning: [] }
  }

  const server = createServer(async (req, res) => {
    try {
      if (req.method === 'GET' && req.url === '/v1/models') {
        res.writeHead(200, { 'Content-Type': 'application/json' })
        return res.end(JSON.stringify({ object: 'list', data: [{ id: 'scripted-e2e', object: 'model' }] }))
      }
      let raw = ''
      for await (const c of req) raw += c
      const parsed = JSON.parse(raw)
      const { messages = [], stream } = parsed
      const userIndices = messages
        .map((m, idx) => (m.role === 'user' && typeof m.content === 'string' && !m.content.includes('<runtime_data>') ? idx : -1))
        .filter(idx => idx >= 0)
      const userIdx = userIndices.length ? userIndices.at(-1) : -1
      const userMessage = userIdx >= 0 ? messages[userIdx].content : ''
      const receipts = messages.slice(userIdx + 1).filter(m => m.role === 'tool').map(m => {
        try { return JSON.parse(m.content) } catch { return { raw: m.content } }
      })
      const ctx = {
        messages,
        userMessage,
        turnIndex: Math.max(0, userIndices.length - 1),
        requestIndex: requests.length,
        rawBody: parsed,
      }
      requests.push({ ts: Date.now(), turnIndex: ctx.turnIndex, userMessage, messages, receipts })

      const directive = normalizeDirective(await activePlan(receipts, ctx))
      if (typeof directive.httpStatus === 'number') {
        res.writeHead(directive.httpStatus, { 'Content-Type': 'application/json' })
        const body = directive.body ?? { error: { message: `Injected HTTP ${directive.httpStatus}` } }
        return res.end(typeof body === 'string' ? body : JSON.stringify(body))
      }

      const toolCalls = directive.toolCalls.map((tc, index) => ({
        index,
        id: tc.id || `call_${crypto.randomUUID().slice(0, 8)}`,
        type: 'function',
        function: { name: tc.name, arguments: typeof tc.args === 'string' ? tc.args : JSON.stringify(tc.args ?? {}) },
      }))
      const finish_reason = toolCalls.length > 0 ? 'tool_calls' : 'stop'
      const common = { id: `cmpl_${crypto.randomUUID().slice(0, 8)}`, created: Math.floor(Date.now() / 1000), model: 'scripted-e2e' }

      if (stream) {
        res.writeHead(200, { 'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache' })
        const emitChunk = (delta, fr = null) => {
          if (res.destroyed || res.writableEnded) return false
          res.write(`data: ${JSON.stringify({ ...common, object: 'chat.completion.chunk', choices: [{ index: 0, delta, finish_reason: fr }] })}\n\n`)
          return true
        }
        let sentRole = false
        for (const r of directive.reasoning) {
          if (!emitChunk({ ...(sentRole ? {} : { role: 'assistant' }), reasoning_content: r })) return
          sentRole = true
          if (directive.delayMs) await sleepAbortable(directive.delayMs, res)
        }
        for (const txt of directive.content) {
          if (!emitChunk({ ...(sentRole ? {} : { role: 'assistant' }), content: txt })) return
          sentRole = true
          if (directive.delayMs) await sleepAbortable(directive.delayMs, res)
        }
        if (toolCalls.length > 0) {
          if (!emitChunk({ ...(sentRole ? {} : { role: 'assistant' }), tool_calls: toolCalls })) return
          sentRole = true
        }
        if (directive.hangMs) await sleepAbortable(directive.hangMs, res)
        if (!res.destroyed && !res.writableEnded) {
          emitChunk({}, finish_reason)
          if (directive.usage) {
            res.write(`data: ${JSON.stringify({ ...common, object: 'chat.completion.chunk', choices: [], usage: directive.usage })}\n\n`)
          }
          res.end('data: [DONE]\n\n')
        }
      } else {
        if (directive.delayMs) await sleepAbortable(directive.delayMs, res)
        if (directive.hangMs) await sleepAbortable(directive.hangMs, res)
        if (res.destroyed || res.writableEnded) return
        const msg = {
          role: 'assistant',
          ...(directive.reasoning.length ? { reasoning_content: directive.reasoning.join('') } : {}),
          ...(directive.content.length ? { content: directive.content.join('') } : {}),
          ...(toolCalls.length ? { tool_calls: toolCalls } : {}),
        }
        res.writeHead(200, { 'Content-Type': 'application/json' })
        res.end(JSON.stringify({
          ...common,
          object: 'chat.completion',
          choices: [{ index: 0, message: msg, finish_reason }],
          ...(directive.usage ? { usage: directive.usage } : {}),
        }))
      }
    } catch (err) {
      errors.push(err?.stack || String(err))
      if (!res.headersSent) res.writeHead(500).end(String(err))
    }
  })
  await new Promise(resolve => server.listen(port, '0.0.0.0', resolve))
  return {
    port: server.address().port,
    setPlan: fn => { activePlan = fn },
    getRequests: () => requests,
    resetRequests: () => { requests.length = 0 },
    errors,
    close: () => new Promise(resolve => {
      server.closeAllConnections?.()
      server.close(resolve)
    }),
  }
}

/** Verify exported .zip review package SHA-256 manifest and extract .vsp3 base64 for independent reopen. */
export function inspectReviewPackageZip(zipBuf, savePath = null) {
  assert.equal(zipBuf[0], 0x50)
  assert.equal(zipBuf[1], 0x4b)
  if (savePath) writeFileSync(savePath, zipBuf)
  const out = execFileSync('python3', ['-c', `
import base64, hashlib, io, json, sys, zipfile
with zipfile.ZipFile(io.BytesIO(sys.stdin.buffer.read())) as zf:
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
        'html': html, 'svg_count': html.count('<svg'),
    }))
`], { input: zipBuf, encoding: 'utf-8', maxBuffer: 64 * 1024 * 1024 })
  return JSON.parse(out.trim())
}

// Wait for the connected composer, then submit once. A previous thread id is not an acknowledgement.
export async function submitTurn(page, prompt, timeout = 15_000) {
  const input = page.locator('[data-testid="copilot-input"]')
  const send = page.locator('[data-testid="copilot-send-btn"]')
  try {
    await input.fill(prompt, {timeout})
    const response = page.waitForResponse(r => r.request().method() === 'POST' &&
      /\/api\/agent3\/threads\/[^/]+\/turns$/.test(new URL(r.url()).pathname), {timeout})
    const [ack] = await Promise.all([response, send.click({timeout})])
    if (!ack.ok()) throw Error(`HTTP ${ack.status()}`)
    return decodeURIComponent(new URL(ack.url()).pathname.split('/').at(-2))
  } catch (err) {
    throw Error(`submission: ${err.message.split('\n')[0]}; no automatic retry`)
  }
}

export async function inspectAeroDeck(page) {
  const tab = page.locator('[data-testid="deck-tab-aero"]')
  const pane = page.locator('[data-testid="aero-performance-pane"]')
  try {
    if (await tab.getAttribute('aria-selected', {timeout: 1500}) !== 'true') await tab.click({timeout: 1500})
    await pane.waitFor({state:'visible', timeout:1500})
  } catch {
    return {issue:'ui_locator', polarCircles:0, charts:[]}
  }
  const points = pane.locator('.deck-card:not(.is-stale) > svg circle:visible').filter({hasText:/CL=.*CD=/})
  await points.nth(1).waitFor({state:'visible', timeout:1500}).catch(() => {})
  const polarCircles = await points.count()
  const charts = await pane.locator('.deck-card:not(.is-stale) svg[data-testid]:visible').evaluateAll(nodes =>
    nodes.filter(n => n.querySelector('path[d],polyline[points]')).map(n => n.dataset.testid))
  const stale = await pane.locator('.aero-sync-pill.is-stale').isVisible()
  const synced = await pane.locator('.aero-sync-pill.is-synced').isVisible()
  return {polarCircles, charts, issue:stale ? 'stale' : !synced ? 'not_synced' : polarCircles < 2 ? 'missing_polar' : null}
}
