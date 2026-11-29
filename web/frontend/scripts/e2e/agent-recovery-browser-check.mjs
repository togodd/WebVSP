import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
const require = createRequire(new URL('../../package.json', import.meta.url))
const { chromium } = require('playwright-core')
// Run against a disposable backend home: the check creates project/thread records.
const base = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:8090'
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, headless: true, args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const context = await browser.newContext()
  const page = await context.newPage()
  const errors = []
  const calls = []
  page.on('pageerror', error => errors.push(error.message))
  page.on('request', request => {
    if (request.method() === 'POST' && /\/api\/(projects|agent3\/threads)$/.test(request.url())) calls.push(request.url())
  })
  await page.addInitScript(() => {
    if (!sessionStorage.getItem('recovery-fixture')) {
      localStorage.setItem('webvsp.agent.project', 'deleted-project')
      localStorage.setItem('webvsp.agent3.thread', 'deleted-thread')
      localStorage.setItem('webvsp.rightDock', JSON.stringify({tool:'agent',open:true,width:460}))
      sessionStorage.setItem('recovery-fixture', '1')
    }
  })
  await page.goto(base, { waitUntil: 'domcontentloaded' })
  await page.waitForFunction(() => {
    const id = localStorage.getItem('webvsp.agent3.thread')
    return id && id !== 'deleted-thread' && document.querySelector('[data-testid="wb-thread-select"]')?.value === id
  }, null, {timeout:60000})
  const initial = await page.evaluate(() => ({ project: localStorage.getItem('webvsp.agent.project'), thread: localStorage.getItem('webvsp.agent3.thread') }))
  assert.notEqual(initial.project, 'deleted-project')
  assert.equal(calls.filter(url => url.endsWith('/projects')).length, 1)
  assert.equal(calls.filter(url => url.endsWith('/threads')).length, 1)
  // Delete only the disposable test thread while its event stream is live.
  assert.equal((await context.request.delete(`${base}/api/agent3/threads/${initial.thread}`)).status(), 200)
  // Interrupt the established SSE connection so the client observes the deleted record.
  await context.setOffline(true)
  await page.waitForTimeout(300)
  await context.setOffline(false)
  await page.waitForFunction(old => {
    const id = localStorage.getItem('webvsp.agent3.thread')
    return id && id !== old && document.querySelector('[data-testid="wb-thread-select"]')?.value === id
  }, initial.thread, {timeout:60000})
  const after = await page.evaluate(() => ({ project: localStorage.getItem('webvsp.agent.project'), thread: localStorage.getItem('webvsp.agent3.thread') }))
  assert.equal(after.project, initial.project)
  assert.notEqual(after.thread, initial.thread)
  await page.reload()
  await page.waitForFunction(id => document.querySelector('[data-testid="wb-thread-select"]')?.value === id, after.thread)
  assert.equal(calls.filter(url => url.endsWith('/projects')).length, 1)
  assert.equal(calls.filter(url => url.endsWith('/threads')).length, 2)
  assert.deepEqual(errors, [])
  console.log(JSON.stringify({staleProjectRecovered:true,staleThreadRecovered:true,deletedLiveThreadRecovered:true,reloadReusedThread:true,noDuplicateCreation:true}))
} finally { await browser.close() }
