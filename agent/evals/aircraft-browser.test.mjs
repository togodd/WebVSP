import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { createHash } from 'node:crypto'
import { launchBrowser, reopenInFreshWasm, submitTurn, inspectAeroDeck } from '../../web/frontend/scripts/e2e/_helpers.mjs'

const origin = 'http://127.0.0.1:18094'
const local = path => new URL(path, import.meta.url)
const ridge = JSON.parse(readFileSync(local('./aircraft-failures.json')))['70a976b31e']
const hash = ridge.events.at(-1).payload.data.snapshot_sha256
const candidate = local('../../docs/agent-evolution/aircraft-loop-phase1-20261213/glider-candidate.vsp3')

test('reopen archived candidate bytes, not a workspace delivery', async t => {
  const bytes = readFileSync(candidate)
  assert.equal(createHash('sha256').update(bytes).digest('hex'),hash)
  const browser = await launchBrowser()
  t.after(() => browser.close())
  const ctx = await browser.newContext({serviceWorkers:'block'})
  await ctx.route('**/*', route => {
    const url = new URL(route.request().url())
    if (url.origin !== origin || !/^\/wasm\/vsp[\w.]+$/.test(url.pathname)) return route.abort()
    return route.fulfill({headers:{'Cross-Origin-Embedder-Policy':'require-corp'},path:local('../../web/frontend/public'+url.pathname).pathname})
  })
  const model = await reopenInFreshWasm(ctx,origin,bytes.toString('base64'))
  const wing = model.geometries.find(g => g.name === 'MainWing')
  t.diagnostic(JSON.stringify({hash,count:model.geometry_count, geoms:model.geometries.map(({name,type})=>({name,type})), span:wing?.parms.TotalSpan, area:wing?.parms.TotalArea}))
  assert.deepEqual(model.geometries.map(({name,type}) => ({name,type})),ridge.events.at(-2).payload.data.geometries)
  assert.equal(model.geometries.filter(g => g.type === 'Propeller').length,1)
  assert.ok(Math.abs(wing.parms.TotalSpan - 17.2) < .01)
  assert.ok(Math.abs(wing.parms.TotalArea - 17.6) < .01)
})

test('offline DOM contract only: delayed readiness, fresh POST, rejection, polar and stale envelope', async t => {
  const browser = await launchBrowser()
  t.after(() => browser.close())
  const page = await browser.newPage()
  let sent = 0
  await page.route('**/*', route => {
    if (route.request().method() === 'POST') return route.fulfill({status:++sent === 1 ? 200 : 409,body:'{}'})
    return route.fulfill({contentType:'text/html',body:`
      <textarea data-testid="copilot-input" oninput="setTimeout(()=>send.disabled=false,90)"></textarea>
      <button id="send" disabled data-testid="copilot-send-btn" onclick="fetch('/api/agent3/threads/demo/turns',{method:'POST'})">Send</button>
      <button data-testid="deck-tab-aero" aria-selected="true" onclick="pane.hidden=true">Aero</button>
      <div data-testid="aero-performance-pane" id="pane"><span class="aero-sync-pill is-synced">Synced</span>
      <div class="deck-card"><svg><circle cx="20" cy="20" r="3"><title>α=0° CL=0.3 CD=0.02</title></circle>
      <circle cx="40" cy="30" r="3"><title>α=2° CL=0.5 CD=0.03</title></circle></svg></div>
      <div class="deck-card is-stale"><svg data-testid="wb-svg-flight-envelope"><path d="M0,0 L20,20"/></svg></div></div>`})
  })
  await page.goto(origin)
  assert.equal(await submitTurn(page, 'check',2000),'demo')
  await assert.rejects(submitTurn(page,'again',2000), /submission: HTTP 409/)
  assert.equal(sent,2)
  assert.deepEqual(await inspectAeroDeck(page),{polarCircles:2, charts:[],issue:null})
  await page.locator('.deck-card.is-stale').evaluate(el => el.classList.remove('is-stale'))
  assert.deepEqual((await inspectAeroDeck(page)).charts,['wb-svg-flight-envelope'])
  await page.locator('.aero-sync-pill').evaluate(el => el.className='aero-sync-pill is-stale')
  assert.equal((await inspectAeroDeck(page)).issue,'stale')
  await page.locator('[data-testid=deck-tab-aero]').evaluate(el => el.remove())
  assert.equal((await inspectAeroDeck(page)).issue,'ui_locator')
})
