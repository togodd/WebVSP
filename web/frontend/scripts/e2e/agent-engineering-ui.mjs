// Self-contained real native Agent workbench regression. All project state is disposable.
import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { dirname, join } from 'node:path'
import { once } from 'node:events'
import { createServer as createHttpServer } from 'node:http'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import { chromium } from 'playwright-core'

const start = performance.now()
const externalPage = process.env.WEBVSP_TEST_PAGE
const evidencePath = process.env.WEBVSP_EVIDENCE_PATH ?? '/tmp/webvsp-engineering-ui.json'
const screenshotPath = name => join(dirname(evidencePath), name)
let server
let browser
let liveSse
const sseClients = new Set()
const waitForPage = async (page, predicate, arg, timeout = 30000) => {
  const deadline = Date.now() + timeout
  while (Date.now() < deadline) {
    if (await page.evaluate(predicate, arg)) return
    await new Promise(resolve => setTimeout(resolve, 100))
  }
  throw new Error(`Timed out waiting for browser state after ${timeout} ms`)
}
try {
  if (!externalPage) {
    server = await createServer({
      root: fileURLToPath(new URL('../../', import.meta.url)),
      logLevel: 'warn',
      server: { host: '127.0.0.1', port: 0, hmr: false, watch: null },
    })
    await server.listen()
  }
  const origin = new URL(externalPage ?? server.resolvedUrls.local[0]).origin
  const { hostname, port } = new URL(origin)
  assert.ok(['localhost', '127.0.0.1'].includes(hostname) && !['8090', '8765'].includes(port))
  browser = await chromium.launch({
    executablePath: process.env.WEBVSP_TEST_CHROMIUM,
    args: ['--no-sandbox', '--disable-dev-shm-usage', '--enable-unsafe-swiftshader'],
  })
  const page = await browser.newPage()
  page.setDefaultTimeout(20000)
  const thread = { id: 'ui-thread', project_id: 'ui-test', title: 'Engineering UI', status: 'idle', last_seq: 0, updated_at: new Date().toISOString() }
  const turns = []
  const streamEvents = []
  const durableFrame = event => `id: ${event.seq}\nevent: ${event.type}\ndata: ${JSON.stringify(event)}\n\n`
  liveSse = createHttpServer((request, response) => {
    const url = new URL(request.url, origin)
    if (url.pathname !== '/api/agent3/threads/ui-thread/events') {
      response.writeHead(404).end()
      return
    }
    response.writeHead(200, {
      'Content-Type': 'text/event-stream', 'Cache-Control': 'no-cache', 'Access-Control-Allow-Origin': origin,
    })
    const after = Math.max(Number(url.searchParams.get('after')), Number(request.headers['last-event-id'] ?? 0))
    response.write(': ready\n\n')
    for (const event of streamEvents) if (event.seq > after) response.write(durableFrame(event))
    sseClients.add(response)
    response.on('close', () => sseClients.delete(response))
  })
  liveSse.listen(0, '127.0.0.1')
  await once(liveSse, 'listening')
  const streamOrigin = `http://127.0.0.1:${liveSse.address().port}`
  const emitDraft = (type, text) => {
    assert.ok(sseClients.size > 0, 'The transient frame requires an open SSE connection')
    const payload = { thread_id: thread.id, run_id: 'ui-run', text }
    for (const response of sseClients) response.write(`event: ${type}\ndata: ${JSON.stringify(payload)}\n\n`)
  }
  const answers = []
  const probes = []
  const fixed = process.env.WEBVSP_E2E_CUSTOM_PROVIDER !== '1'
  const threadList = [thread]
  const project = { id: 'ui-test', name: 'Engineering UI', stage: 'requirements', status: 'active' }
  const presets = ['opencode_go', 'deepseek', 'openai', 'anthropic_compat', 'siliconflow', 'openrouter', 'ollama', 'custom']
    .map((id, index) => ({ id, name: id, kind: id === 'ollama' ? 'ollama' : 'openai_compat', base_url: origin,
      default_model: index === 0 ? 'deterministic-ui' : '', enabled: true, active: index === 0,
      key_present: false, key_hint: '', models: [], fixed }))
  const defaults = { readonly_compute: 'allow', isolated_modeling: 'allow', workspace_write: 'ask', live_model_edit: 'ask' }
  const domains = Object.fromEntries(Object.keys(defaults).map(key => [key, {
    zh: key, en: key, capabilities: { zh: ['模型'], en: ['Models'] },
  }]))
  let policy = { project_id: 'ui-test', ...defaults, domains, grants_count: 1 }
  let embedder = { mode: 'lexical', base_url: '', model: '', dim: 256, active_provider: 'lexical-trigram',
    key_present: false, key_hint: '', vectors: true }
  const emit = (type, payload, runId = 'ui-run') => {
    const event = { thread_id: thread.id, run_id: runId, seq: streamEvents.length + 1,
      type, payload, created_at: new Date().toISOString() }
    streamEvents.push(event)
    for (const response of sseClients) response.write(durableFrame(event))
    return event
  }
  const tool = (name, data, ok = true) => {
    const call_id = `call-${streamEvents.length + 1}`
    emit('tool_call', { tool: name, call_id })
    emit('tool_result', { tool: name, call_id, ok, data })
  }
  const builtinSkill = (id, name, description, body) => ({
    id, name, version: '1.0.0', path: `/data/builtin-skills/${name}`, state: 'enabled',
    digest: `${id}-digest`, permissions: [], builtin: true, readonly: true, source: 'builtin',
    enabled: true, description, scripts: [], references: ['parameters.md'], body,
  })
  const mockSkills = [
    builtinSkill('sk_builtin_1', 'aircraft-concept-design', 'Size a fixed-wing concept.',
      '# Concept design\n\n- Check the constraints first.\n- Use `Sref`.\n\n```text\nSI units\n```'),
    builtinSkill('sk_builtin_2', 'openvsp-native-modeling', 'Build native OpenVSP geometry.',
      '# Native modeling\n\nUse vspkit and read parameters back.'),
    builtinSkill('sk_builtin_3', 'aero-stability-analysis', 'Run VSPAERO and stability checks.',
      '# Aero analysis\n\nCheck alpha coverage and residuals.'),
    builtinSkill('sk_builtin_4', 'verification-and-delivery', 'Verify evidence before delivery.',
      '# Verification\n\nCite the saved model and analysis.'),
    {
      id: 'sk_archived_1', name: 'legacy-rules', version: '0.1.0', path: '/data/uploads/legacy',
      state: 'archived', digest: 'legacy', permissions: [], enabled: false,
      description: 'Archived history must not be shown.', scripts: [], references: [],
    },
  ]
  let skillSequence = 0
  const mockMemory = [
    { id: 'mem_proposed', project_id: 'ui-test', kind: 'decision', text: 'Prefer a high wing.', status: 'proposed' },
    { id: 'mem_active', project_id: 'ui-test', kind: 'preference', text: 'Use SI units.', status: 'approved' },
  ]
  const mockGrants = [
    { id: 'grant_1', tool: 'workspace', scope: 'project', thread_id: '' },
  ]
  const mockSources = [
    { id: 'src_project', project_id: 'ui-test', collection: 'default', path: '/work/handbook.pdf', status: 'active', generation: 1 },
    { id: 'src_reference', project_id: 'reference', collection: 'default', path: '/data/reference/standards.md', status: 'active', generation: 1 },
  ]
  await page.route(`${origin}/api/**`, async route => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    const endpoint = '/api/agent3/threads/ui-thread'
    if (path === '/api/agent3/threads' && request.method() === 'POST') {
      const item = { ...thread, id: 'ui-new', title: 'New thread' }
      threadList.unshift(item)
      return route.fulfill({ json: item })
    }
    if (path === '/api/agent3/threads/ui-new/events') {
      return route.fulfill({ contentType: 'text/event-stream', body: ': ready\n\n' })
    }
    if (path === '/api/agent3/threads/ui-new') return route.fulfill({ json: { thread: threadList[0], events: [] } })
    if (path === `${endpoint}/trace`) {
      return route.fulfill({ json: { thread_id: thread.id, last_seq: 0, turns: [], summary: {} } })
    }
    if (path === `${endpoint}/extract-memory`) {
      const item = { id: 'extracted', project_id: 'ui-test', kind: 'assumption', text: 'Use steady flow.',
        status: 'proposed', source_thread_title: thread.title }
      mockMemory.push(item)
      emit('memory_proposed', { count: 1, items: [item] })
      return route.fulfill({ json: { created: [item], skipped: 0 } })
    }
    if (path === '/api/agent3/providers') return route.fulfill({ json: presets })
    if (path.startsWith('/api/agent3/providers/')) {
      const item = presets.find(entry => entry.id === path.split('/').at(-1))
      presets.forEach(entry => { entry.active = entry === item })
      Object.assign(item, request.postDataJSON())
      return route.fulfill({ json: item })
    }
    if (path === '/api/agent3/provider/fetch-models') return route.fulfill({
      json: { models: [{ id: 'deterministic-ui', label: 'Deterministic', capabilities: ['chat', 'reasoning', 'tools'] }] },
    })
    if (path === '/api/agent3/embedder/test') return route.fulfill({
      json: { ok: true, dim: 1024, latency_ms: 86, mode: 'ollama', model: 'bge-m3' },
    })
    if (path === '/api/agent3/embedder/config') {
      if (request.method() === 'PUT') embedder = { ...embedder, ...request.postDataJSON(), reindex_recommended: true }
      return route.fulfill({ json: embedder })
    }
    if (path === '/api/agent3/permissions' || path === '/api/agent3/permissions/reset') {
      if (request.method() === 'PUT') policy = { ...policy, ...request.postDataJSON() }
      if (path.endsWith('/reset')) policy = { ...policy, ...defaults }
      return route.fulfill({ json: policy })
    }
    if (path === `${endpoint}/turns`) {
      const payload = request.postDataJSON()
      turns.push(payload)
      const message = emit('user_message', payload)
      return route.fulfill({ status: 202, json: { run: { id: 'ui-run' }, status: 'idle', message } })
    }
    if (path === '/api/agent3/provider/test') {
      const payload = request.postDataJSON()
      probes.push(payload)
      return route.fulfill({ json: {
        ok: true, model: 'deterministic-ui', latency_ms: 42,
        reasoning_effort: payload.reasoning_effort, via_proxy: fixed,
      } })
    }
    if (path === '/api/agent3/skills' && request.method() === 'GET') {
      return route.fulfill({ json: mockSkills })
    }
    if (path === '/api/agent3/skills/create') {
      const payload = request.postDataJSON()
      skillSequence += 1
      const created = {
        id: `sk_custom_${skillSequence}`, name: payload.name, version: '1.0.0',
        path: `/data/uploads/${payload.name}`, state: 'enabled', digest: `custom-${skillSequence}`,
        permissions: [], enabled: true, builtin: false, readonly: false, source: 'custom',
        description: payload.description, body: payload.body, scripts: [], references: [],
      }
      mockSkills.push(created)
      return route.fulfill({ json: created })
    }
    if (path === '/api/agent3/skills/upload') {
      const created = {
        id: 'sk_uploaded_1', name: 'uploaded-rules', version: '1.0.0',
        path: '/data/uploads/uploaded-rules', state: 'enabled', digest: 'uploaded',
        permissions: [], enabled: true, builtin: false, readonly: false, source: 'custom',
        description: 'Uploaded method.', body: '# Uploaded', scripts: [], references: [],
      }
      mockSkills.push(created)
      return route.fulfill({ json: created })
    }
    if (path === '/api/agent3/knowledge/sources') {
      return route.fulfill({ json: mockSources.filter((item) => item.status === 'active') })
    }
    if (path === '/api/agent3/knowledge/embedder') {
      return route.fulfill({ json: { provider: 'lexical', dim: 0, vectors: false, rebuilt: false } })
    }
    if (path === '/api/agent3/knowledge/sources/src_reference/content') {
      return route.fulfill({ json: {
        id: 'src_reference', name: 'standards.md', truncated: false, body: '# Sizing standard\n\n- Verify Sref.',
      } })
    }
    if (path === '/api/agent3/knowledge/search') {
      return route.fulfill({ json: {
        results: [{
          id: 'chunk_1', source_path: '/work/handbook.pdf', page: 2,
          text: 'Use the same Sref before comparing lift.', score: 1, generation: 1,
        }],
        citations: [],
      } })
    }
    if (path === '/api/agent3/knowledge/reindex') {
      return route.fulfill({ json: { chunks: 3 } })
    }
    if (path === '/api/agent3/knowledge/remove') {
      const source = mockSources.find((item) => item.id === new URL(request.url()).searchParams.get('source_id'))
      if (source) source.status = 'removed'
      return route.fulfill({ json: { status: 'removed' } })
    }
    if (path === '/api/agent3/memory' && request.method() === 'GET') {
      return route.fulfill({ json: mockMemory })
    }
    if (path === '/api/agent3/memory' && request.method() === 'POST') {
      const payload = request.postDataJSON()
      const created = {
        id: `mem_${mockMemory.length + 1}`, project_id: 'ui-test', kind: payload.kind,
        text: payload.text, status: payload.auto_approve ? 'approved' : 'proposed',
      }
      mockMemory.push(created)
      return route.fulfill({ json: created })
    }
    if (path.startsWith('/api/agent3/memory/')) {
      const [, , , , id, action] = path.split('/')
      const item = mockMemory.find((entry) => entry.id === id)
      if (item) {
        const edits = action === 'decide' ? request.postDataJSON() : {}
        item.status = action === 'forget' ? 'forgotten' : edits.approved ? 'approved' : 'rejected'
        if (edits.approved && edits.text) Object.assign(item, { text: edits.text, kind: edits.kind })
      }
      return route.fulfill({ json: { ok: true } })
    }
    if (path === '/api/agent3/grants') {
      return route.fulfill({ json: mockGrants })
    }
    if (path.startsWith('/api/agent3/grants/')) {
      const index = mockGrants.findIndex((item) => item.id === path.split('/').at(-1))
      if (index >= 0) mockGrants.splice(index, 1)
      return route.fulfill({ json: { deleted: 'grant_1' } })
    }
    if (path.startsWith('/api/agent3/skills/')) {
      const [, , , , id, action] = path.split('/')
      const skill = mockSkills.find((item) => item.id === id)
      if (!skill) return route.fulfill({ status: 404, json: { detail: { code: 'SKILL_NOT_FOUND' } } })
      if (action === 'content') {
        return route.fulfill({ json: {
          id: skill.id, name: skill.name, version: skill.version, builtin: Boolean(skill.builtin),
          readonly: Boolean(skill.builtin), description: skill.description,
          body: skill.body ?? '# Method\n\nRead the evidence.', references: skill.references ?? [],
          raw_bytes: 128,
        } })
      }
      if (action === 'reference') {
        assert.equal(new URL(request.url()).searchParams.get('path'), 'parameters.md')
        return route.fulfill({ json: { path: 'parameters.md', body: '# Parameter reference\n\nUse `Sref`.',
          bytes: 35, sha256: '' } })
      }
      if (action === 'toggle') {
        skill.enabled = request.postDataJSON().enabled
        skill.state = skill.enabled ? 'enabled' : 'revoked'
        return route.fulfill({ json: skill })
      }
      if (request.method() === 'DELETE') {
        mockSkills.splice(mockSkills.indexOf(skill), 1)
        return route.fulfill({ json: { deleted: skill.id, name: skill.name } })
      }
    }
    if (path === '/api/agent3/questions/mass/answer') {
      const answer = request.postDataJSON()
      answers.push(answer)
      emit('question_answered', { question_id: 'mass', answer }, 'question-run')
      emit('run_state', { status: 'idle' }, 'question-run')
      return route.fulfill({ json: { status: 'resumed', thread_id: thread.id } })
    }
    const json = {
      '/api/health': { status: 'ok' },
      '/api/projects': request.method() === 'POST' ? project : [project],
      '/api/projects/ui-test': { project, requirements: null, concepts: [], sizing: null, comparison: null,
        performance: null, geometry: null, assumptions: [], constraints: [], tasks: [], revisions: [],
        pending_approval: null, events: [], tool_executions: [], constraints_summary: null },
      '/api/agent/model': { configured: true, model: 'deterministic-ui' },
      '/api/agent3/provider': { configured: true, model: 'deterministic-ui', base_url: origin, retry: 'default',
        models: [{ id: 'deterministic-ui', label: 'Engineering UI', default: true }], persisted: false, fixed },
      '/api/agent3/usage': { calls: 0, prompt_tokens: 0, completion_tokens: 0 },
      '/api/agent3/verifier': { ready: false, items: [] },
      '/api/agent3/threads': threadList,
      [endpoint]: { thread: { ...thread, last_seq: streamEvents.length }, events: streamEvents },
      [`${endpoint}/engineering-task`]: { task: null },
    }[path] ?? []
    return route.fulfill({ json })
  })
  const pageErrors = []
  const consoleErrors = []
  page.on('pageerror', error => { pageErrors.push(error.message); console.error(error) })
  page.on('console', message => {
    if (message.type() === 'error') consoleErrors.push(message.text())
  })
  const sockets = []
  await page.routeWebSocket(`${origin.replace(/^http/, 'ws')}/ws/host**`, socket => {
    sockets.push(socket)
    socket.onMessage(() => {})
  })
  await page.addInitScript(fixtureOrigin => {
    const NativeEventSource = window.EventSource
    window.EventSource = class extends NativeEventSource {
      constructor(input, options) {
        const url = new URL(input, window.location.origin)
        if (url.pathname === '/api/agent3/threads/ui-thread/events') {
          super(new URL(url.pathname + url.search, fixtureOrigin), options)
        } else {
          super(input, options)
        }
      }
    }
    localStorage.setItem('webvsp.agent.base', window.location.origin)
    localStorage.setItem('webvsp-locale', 'en')
    if (!localStorage.getItem('webvsp.rightDock')) {
      localStorage.setItem('webvsp.rightDock', JSON.stringify({ tool: 'geometry', open: true, width: 360 }))
    }
    const request = window.requestAnimationFrame.bind(window)
    let count = 0
    window.requestAnimationFrame = callback => request(time => {
      count++
      callback(time)
    })
    Object.defineProperty(window, '__webvspFrameCount', { get: () => count })
    const create = URL.createObjectURL.bind(URL)
    const revoke = URL.revokeObjectURL.bind(URL)
    const imageUrls = new Set()
    URL.createObjectURL = blob => {
      const url = create(blob)
      if (blob.type === 'image/png') imageUrls.add(url)
      return url
    }
    URL.revokeObjectURL = url => { imageUrls.delete(url); revoke(url) }
    window.__engineeringImageUrls = imageUrls
  }, streamOrigin)
  const lazyRequests = new Set()
  page.on('request', request => lazyRequests.add(new URL(request.url()).pathname))
  await page.goto(`${origin}/?python=1`, { waitUntil: 'domcontentloaded', timeout: 45000 })
  await page.waitForFunction(() => !!window.__webvspIsolated)
  const lazyPanels = [
    ['console-open', 'console-window', '/src/console/PythonConsole.tsx'],
    ['side-tab-inspector', 'engineering-inspector', '/src/agent/EngineeringInspector.tsx'],
    ['agent-open', 'agent-drawer', '/src/agent/workbench/Workbench.tsx'],
  ]
  for (const [, , path] of lazyPanels) assert.ok(!lazyRequests.has(path), `${path} loaded before its panel opened`)
  for (const [button, panel, path] of lazyPanels) {
    await page.getByTestId(button).click()
    await page.getByTestId(panel).waitFor()
    assert.ok(lazyRequests.has(path), `${path} did not load when its panel opened`)
  }
  const input = page.getByTestId('agent-input')
  const starters = page.locator('.wb-starters button')
  await starters.first().waitFor()
  assert.match(await starters.first().textContent(), /Fixed-wing design/)
  assert.equal(await starters.count(), 5)
  const header = page.getByTestId('wb-cad-header')
  assert.equal((await header.boundingBox()).height, 36)
  assert.equal(await header.locator('select').count(), 0)
  const setLocale = locale => page.evaluate(async next =>
    (await import('/src/i18n/index.ts')).useLocale.getState().setLocale(next), locale)
  const bounds = await header.evaluate(element => {
    const drawer = element.closest('[data-testid="agent-drawer"]').getBoundingClientRect()
    const dock = element.closest('.right-dock-content').getBoundingClientRect()
    const picker = element.querySelector('[data-testid="wb-thread-picker"]').getBoundingClientRect()
    const add = element.querySelector('[data-testid="wb-new-thread"]').getBoundingClientRect()
    const settings = element.querySelector('[data-testid="wb-nav-settings"]').getBoundingClientRect()
    return { dock_width_px: dock.width, drawer_width_px: drawer.width, plus_gap_px: add.left - picker.right,
      settings_right_px: settings.right, drawer_right_px: drawer.right,
      settings_clearance_px: drawer.right - settings.right }
  })
  assert.equal(bounds.dock_width_px, 360)
  assert.ok(bounds.plus_gap_px >= 0 && bounds.plus_gap_px < 16, JSON.stringify(bounds))
  assert.ok(bounds.settings_right_px <= bounds.drawer_right_px, JSON.stringify(bounds))
  await setLocale('zh')
  await page.getByTestId('wb-nav-trace').filter({ hasText: /^轨迹$/ }).waitFor()
  await setLocale('en')
  const dockResize = page.getByRole('separator', { name: 'Resize right dock' })
  for (let i = 0; i < 5; i++) await dockResize.press('ArrowLeft')
  assert.equal(await page.getByTestId('composer-meta').count(), 0)
  await page.getByTestId('wb-thread-picker').click()
  const threadSearch = page.getByRole('searchbox', { name: 'Search threads' })
  await threadSearch.fill('missing thread')
  await page.getByText('No threads', { exact: true }).waitFor()
  await threadSearch.press('Escape')
  await input.fill('Disposable draft')
  await page.getByTestId('wb-new-thread').click()
  await page.getByTestId('wb-thread-picker').getByText('New thread').waitFor()
  assert.equal(await input.inputValue(), '')
  await page.getByTestId('wb-thread-picker').click()
  await page.getByRole('searchbox', { name: 'Search threads' }).fill('Engineering UI')
  await page.getByRole('button', { name: 'Engineering UI', exact: true }).click()
  await page.getByTestId('wb-thread-picker').getByText('Engineering UI').waitFor()
  await page.getByTestId('wb-plus').click()
  const plus = page.getByTestId('wb-plus-menu')
  await plus.getByRole('group', { name: 'Attachments' }).waitFor()
  await plus.getByRole('group', { name: 'Context' }).waitFor()
  assert.equal(await plus.evaluate(element => getComputedStyle(element).isolation), 'isolate')
  assert.equal(await plus.evaluate(element => getComputedStyle(element).zIndex), '40')
  await page.keyboard.press('Escape')
  await plus.waitFor({ state: 'detached' })

  await page.getByTestId('wb-nav-resources').click()
  const resourceTabs = page.locator('.wb-resnav [role="tab"]')
  await resourceTabs.first().waitFor()
  assert.equal(await resourceTabs.count(), 3)
  for (const id of ['knowledge', 'skills', 'memory']) {
    assert.equal(await page.getByTestId(`wb-res-${id}`).count(), 1, `missing ${id} tab`)
  }
  assert.equal(await page.getByTestId('wb-res-assets').count(), 0, 'assets tab must be removed')

  await page.getByTestId('wb-res-knowledge').click()
  await page.getByTestId('wb-upload-knowledge').waitFor()
  const referenceSources = page.getByTestId('knowledge-reference-sources')
  await referenceSources.waitFor()
  assert.ok(await referenceSources.getByText('Read-only').count() >= 1)
  assert.equal(await referenceSources.getByRole('button', { name: 'Remove', exact: true }).count(), 0)
  await referenceSources.getByRole('button', { name: 'View', exact: true }).click()
  const standardPreview = page.getByRole('dialog', { name: 'standards.md' })
  await standardPreview.getByRole('heading', { name: 'Sizing standard' }).waitFor()
  await page.keyboard.press('Escape')
  await standardPreview.waitFor({ state: 'detached' })
  await page.getByRole('button', { name: 'Index settings' }).waitFor()

  await page.getByTestId('wb-res-skills').click()
  const builtinSection = page.getByTestId('skills-builtin-section')
  await builtinSection.waitFor()
  assert.equal(await builtinSection.getByTestId('builtin-skill-card').count(), 4)
  assert.equal(await page.getByTestId('custom-skill-card').count(), 0, 'archived skills must stay hidden')
  for (const label of ['Trial', 'Enable', 'Disable', 'Revoke', 'Delete']) {
    assert.equal(await builtinSection.getByRole('button', { name: label }).count(), 0,
      `built-in skills must not expose ${label}`)
  }
  await builtinSection.getByTestId('builtin-skill-card').first().getByRole('button', { name: 'View' }).click()
  const skillPreview = page.locator('dialog.cad-md-modal')
  const markdown = skillPreview.getByTestId('markdown-viewer')
  await markdown.locator('h1').filter({ hasText: /^Concept design$/ }).waitFor()
  assert.equal(await markdown.locator('ul > li').count(), 2)
  assert.match(await markdown.locator('ul code').first().textContent(), /Sref/)
  await markdown.getByRole('button', { name: 'Copy code' }).waitFor()
  await setLocale('zh')
  await markdown.getByRole('button', { name: '原文', exact: true }).click()
  assert.match(await markdown.getByTestId('markdown-source').textContent(), /^# Concept design/)
  assert.equal(await markdown.locator('h1').count(), 0)
  await markdown.getByRole('button', { name: '渲染', exact: true }).click()
  await markdown.getByRole('heading', { name: 'Concept design' }).waitFor()
  await skillPreview.getByRole('button', { name: 'parameters.md', exact: true }).click()
  await markdown.getByRole('heading', { name: 'Parameter reference' }).waitFor()
  await skillPreview.getByRole('button', { name: '正文', exact: true }).click()
  await markdown.getByRole('heading', { name: 'Concept design' }).waitFor()
  await page.keyboard.press('Escape')
  await skillPreview.waitFor({ state: 'detached' })
  await setLocale('en')

  await page.getByTestId('wb-create-skill').click()
  await page.getByTestId('wb-skill-name').fill('uav-sizing-rules')
  await page.getByTestId('wb-skill-description').fill('Use when sizing a UAV wing.')
  await page.getByTestId('wb-skill-body').fill('# Sizing\n\nUse SI units and check span loading.')
  await page.getByTestId('wb-skill-save').click()
  const customCard = page.getByTestId('custom-skill-card').filter({ hasText: 'uav-sizing-rules' })
  await customCard.waitFor()
  assert.match(await customCard.textContent(), /Enabled/)
  await customCard.getByTestId('wb-skill-toggle').click()
  await customCard.getByText('Disabled').waitFor()
  await customCard.getByTestId('wb-skill-toggle').click()
  await customCard.getByText('Enabled').waitFor()
  await customCard.getByRole('button', { name: 'View' }).click()
  const customPreview = page.getByRole('dialog', { name: 'uav-sizing-rules' })
  await customPreview.waitFor()
  await page.mouse.click(10, 10)
  await customPreview.waitFor({ state: 'detached' })
  await customCard.getByRole('button', { name: 'Delete' }).click()
  await customCard.getByRole('button', { name: 'Confirm delete' }).click()
  await customCard.waitFor({ state: 'detached' })
  await customPreview.waitFor({ state: 'detached' })

  await page.getByTestId('wb-res-memory').click()
  await page.getByTestId('wb-memory-input').fill('Cruise at 1500 m.')
  await page.getByTestId('wb-memory-add').click()
  await page.getByTestId('memory-active').getByText('Cruise at 1500 m.').waitFor()

  await page.getByTestId('wb-memory-extract').click()
  const proposal = page.locator('.wb-memory-proposal').filter({ hasText: 'Engineering UI' })
  await proposal.getByTestId('wb-memory-proposal-text').fill('Assume steady flow for sizing.')
  await proposal.getByTestId('wb-memory-approve').click()
  await page.getByTestId('memory-active').getByText('Assume steady flow for sizing.').waitFor()
  await page.getByTestId('wb-memory-badge').waitFor()

  await page.getByTestId('wb-nav-settings').click()
  await page.getByTestId('provider-card').waitFor()
  assert.equal(await page.getByTestId('settings-tab').getByRole('tab').count(), 3)
  assert.equal(await page.locator('.wb-provider-grid button').count(), 8)
  await page.getByTestId('wb-provider-deepseek').click()
  if (!fixed) {
    await page.getByTestId('provider-fetch').click()
    await page.getByRole('button', { name: /Deterministic.*reasoning/ }).click()
    await page.getByTestId('provider-test').click()
    await page.getByTestId('provider-card').getByRole('status').getByText('42 ms').waitFor()
    await page.getByTestId('provider-save').click()
    await waitForPage(page, () => document.querySelector('[data-testid="wb-provider-deepseek"]')?.dataset.active === 'true')
  }
  await page.getByTestId('wb-provider-opencode_go').click()
  if (!fixed) {
    await page.getByTestId('provider-save').click()
    await waitForPage(page, () => document.querySelector('[data-testid="wb-provider-opencode_go"]')?.dataset.active === 'true')
  }
  await page.getByTestId('wb-settings-embedder').click()
  await page.getByTestId('wb-embed-mode').selectOption('ollama')
  await page.getByTestId('wb-embed-probe').click()
  await page.getByTestId('embedder-settings').getByText('1024d · 86 ms').waitFor()
  await page.getByTestId('wb-embed-save').click()
  await page.getByTestId('embedder-settings').getByText('Applied').waitFor()
  assert.equal(embedder.dim, 1024)
  await page.getByTestId('wb-settings-permissions').click()
  const permissions = page.getByTestId('permission-settings')
  await permissions.waitFor()
  assert.equal(await permissions.locator('.wb-permission-row').count(), 4)
  assert.ok(await page.getByTestId('wb-permission-readonly_compute').getByRole('button', { name: 'Auto' }).isDisabled())
  const write = page.getByTestId('wb-permission-workspace_write')
  for (const [label, value] of [['Deny', 'deny'], ['Auto', 'allow'], ['Ask', 'ask']]) {
    await write.getByRole('button', { name: label }).click()
    await waitForPage(page, expected => [...document.querySelectorAll('[data-testid="wb-permission-workspace_write"] button')]
      .some(button => button.textContent === expected && button.getAttribute('aria-pressed') === 'true'), label)
    assert.equal(policy.workspace_write, value)
  }
  await page.getByTestId('wb-permissions-reset').click()
  const grantsCard = page.getByTestId('grants-card')
  await grantsCard.locator('summary').click()
  await grantsCard.getByRole('button', { name: 'Revoke' }).click()
  await grantsCard.waitFor({ state: 'detached' })

  await page.getByTestId('wb-nav-chat').click()
  await starters.first().waitFor()
  await starters.filter({ hasText: 'Tailless trim' }).click()
  assert.match(await input.inputValue(), /elevon mixing.*six-DOF/)
  assert.equal(turns.length, 0)
  await input.fill('')
  await page.getByTestId('geometry-open').click()
  const fixtureCache = process.env.WEBVSP_E2E_FIXTURE_CACHE
  let fixture = fixtureCache ? await readFile(fixtureCache, 'utf8').then(JSON.parse).catch(() => undefined) : undefined
  fixture ??= await page.evaluate(async () => {
    const api = window.__webvspIsolated
    const blank = await api.captureBlankDesignBase()
    const base = await api.runIsolatedPython({ bytes: blank.bytes, name: 'blank' }, `
w = vk.add_wing('Wing', 4, 2, taper=.62, sweep_le_deg=8, dihedral_deg=2, airfoil='2412')
vk.add_wing('Tail', 1.2, .3, x=1.5, airfoil='0012')
vk.set_mass_props(w['geom_id'], mass_kg=12, cg=(.2,0,0))
vk.configure_vspaero(mode='vlm', sref=2, bref=4, cref=.52, xcg=.2, vinf=25, mach=.0735, wakenumiter=16)
`, 'engineering-ui')
    const candidate = await api.runIsolatedPython({ bytes: base.bytes, name: 'candidate' },
      "p=vsp.FindParm(vsp.FindGeomsWithName('Wing')[0],'X_Rel_Location','XForm')\nvsp.SetParmValUpdate(p,0.5)",
      'engineering-ui')
    const options = { analysis: 'vspaero_sweep',
      conditions: { alpha_start_deg: 0, alpha_end_deg: 4, alpha_points: 3 },
      settings: { WakeNumIter: 16, RootWakeNodes: 16, GeomSet: -1, ThinGeomSet: 0 } }
    const baseline = await api.runIsolatedNativeAnalysis({ bytes: base.bytes, name: 'baseline' }, options)
    const analysis = await api.runIsolatedNativeAnalysis({ bytes: candidate.bytes, name: 'candidate' }, options)
    const views = await api.renderIsolatedViews({ bytes: candidate.bytes, name: 'candidate' }, { length_unit: 'm' })
    const encode = bytes => {
      let text = ''
      for (const byte of bytes) text += String.fromCharCode(byte)
      return btoa(text)
    }
    const hash = async bytes => Array.from(
      new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
      byte => byte.toString(16).padStart(2, '0'),
    ).join('')
    const receipt = value => ({
      ...value,
      products: value.products.map((product, index) => ({
        artifact_ref: `product-${index}`, name: product.name,
      })),
    })
    api.disposeIsolatedEngines()
    return {
      base: encode(base.bytes), candidate: encode(candidate.bytes),
      views: encode(views.bytes), baseHash: await hash(base.bytes), candidateHash: await hash(candidate.bytes),
      candidateSummary: candidate.model_summary, candidateGeometries: candidate.geometries,
      baseline: receipt(baseline), analysis: receipt(analysis), products: analysis.products.map((product, index) => ({
        id: `product-${index}`, name: product.name, base64: encode(product.bytes),
      })),
    }
  })
  if (fixtureCache && !await readFile(fixtureCache, 'utf8').then(() => true).catch(() => false))
    await writeFile(fixtureCache, JSON.stringify(fixture))
  assert.notEqual(fixture.candidateHash, fixture.baseHash)
  assert.ok(fixture.products.some(product => product.name.endsWith('.adb')))
  assert.ok(fixture.products.some(product => product.name.endsWith('.adb.cases')))
  assert.ok(fixture.products.some(product => product.name.endsWith('.polar')))
  assert.ok(fixture.analysis.data.spanwise_loads.length > 0)

  const prefix = '/api/projects/ui-test/artifacts'
  const exports = [
    { name: 'shape.stl', body: 'solid shape\nendsolid shape\n' },
    { name: 'projection.svg', body: '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>' },
    { name: 'rotor.bem', body: '...BEM Propeller...\nNum_Sections: 12\nNum_Blade: 3\nDiameter: 1.6\nNormal: 0,0,1\n' },
    { name: 'study.csv', body: 'twist,ld\n2,15.32\n' },
    { name: 'report.md', body: '# Study report\n' },
  ].map(({ name, body }, index) => ({ name, body, artifact_ref: `export-${index}` }))
  await page.route('**/api/projects/ui-test/artifacts**', async route => {
    const path = new URL(route.request().url()).pathname
    if (path === `${prefix}/candidate`) return route.fulfill({ json: {
      id: 'candidate', project_id: 'ui-test', type: 'design_candidate_vsp3',
      content_hash: fixture.candidateHash, metadata: { derived_from: 'base', label: 'Sweep 12° candidate' },
    } })
    if (path === `${prefix}/candidate/raw`) return route.fulfill({
      body: Buffer.from(fixture.candidate, 'base64'), contentType: 'application/octet-stream',
    })
    if (path === `${prefix}/base/raw`) return route.fulfill({
      body: Buffer.from(fixture.base, 'base64'), contentType: 'application/octet-stream',
    })
    if (path === prefix) return route.fulfill({ json: [] })
    if (path === `${prefix}/candidate-analysis/raw`) return route.fulfill({ json: fixture.analysis })
    if (path === `${prefix}/baseline-analysis/raw`) return route.fulfill({ json: fixture.baseline })
    if (path === `${prefix}/views/raw`) return route.fulfill({
      body: Buffer.from(fixture.views, 'base64'), contentType: 'image/png',
    })
    const exported = exports.find(item => path === `${prefix}/${item.artifact_ref}/raw`)
    if (exported) return route.fulfill({ body: exported.body, contentType: 'application/octet-stream' })
    const product = fixture.products.find(item => path === `${prefix}/${item.id}/raw`)
    if (product) return route.fulfill({
      body: Buffer.from(product.base64, 'base64'), contentType: 'application/octet-stream',
    })
    assert.fail(`Unexpected artifact request ${path}`)
  })

  await page.evaluate(async ({ base }) => {
    await window.__webvspFileIO.put('stage3-live.vsp3', base)
    await window.__webvspFileIO.openModel('/work/stage3-live.vsp3')
    await (await import('/src/store.ts')).useStore.getState().loadTree()
  }, { base: fixture.base })
  const tree = page.locator('.geom-tree')
  await tree.getByText('Tail', { exact: true }).click()
  const hud = page.getByTestId('selection-hud')
  await hud.locator('b').filter({ hasText: /^Tail$/ }).waitFor()
  const tailId = await page.evaluate(async () => {
    const model = await window.__webvspEngine.request('GET', '/model')
    return model.active[0]
  })
  assert.ok(tailId)
  await tree.getByText('Wing', { exact: true }).click()
  await hud.locator('b').filter({ hasText: /^Wing$/ }).waitFor()
  await hud.getByText('4.00', { exact: false }).first().waitFor()
  const nativeModel = await page.evaluate(() => window.__webvspEngine.request('GET', '/model'))
  const selected = nativeModel.geoms.find(geometry => geometry.id === nativeModel.active[0])
  assert.equal(selected.name, 'Wing')
  assert.notEqual(selected.id, tailId)
  const liveContextSync = { tailId, wingId: selected.id }
  const context = await page.evaluate(async () =>
    (await import('/src/agent/workbench/browserContext.ts')).captureBrowserContext())
  assert.equal(context.file_name.split('/').at(-1), 'stage3-live.vsp3')
  const selection = context.selected_geometries.find(item => item.id === selected.id)
  assert.ok(Math.abs(selection.dimensions.TotalSpan - 4) < 1e-8)
  assert.ok(Math.abs(selection.dimensions.TotalArea - 2) < 1e-8)

  await page.getByTestId('selection-hud-ai').click()
  await input.waitFor({ timeout: 15000 })
  await page.waitForFunction(selectedName => document.querySelector('[data-testid="agent-input"]')?.value.includes(selectedName),
    selected.name)
  assert.equal(await page.locator('.wb-msg.user').count(), 0, 'AI launcher must only prefill')
  await page.getByTestId('live-context-strip').waitFor()
  assert.match(await page.getByTestId('live-context-strip').textContent(), new RegExp(selected.name))
  await page.screenshot({ path: screenshotPath('viewport-hud.png'), fullPage: false })
  const firstStarter = page.locator('.wb-starters button').first()
  await firstStarter.waitFor()
  assert.match(await firstStarter.textContent(), /Optimize selected part|优化选中部件/)
  assert.equal(await starters.count(), 5)
  assert.match(await starters.nth(4).textContent(), /Hover power/)
  await input.fill('Compare')
  await page.getByTestId('wb-plus').click()
  await page.getByTestId('wb-plus-selection').click()
  assert.equal(await input.inputValue(), `Compare ${selected.name}`)
  assert.equal(turns.length, 0)
  const depth = page.getByRole('combobox', { name: 'Reasoning depth for the next turn' })
  assert.equal(await depth.inputValue(), 'none')
  await depth.selectOption('low')
  await page.locator('.wb-meta-model').click()
  const provider = page.getByTestId('provider-card')
  await provider.waitFor()
  assert.equal(await provider.getByTestId('provider-edit').count(), fixed ? 0 : 1)
  if (!fixed) await provider.getByTestId('provider-edit').click()
  assert.equal(await provider.getByRole('button', { name: 'Standard' }).getAttribute('aria-pressed'), 'true')
  await provider.getByRole('button', { name: 'Deep' }).click()
  await provider.getByTestId('provider-test').click()
  await provider.getByRole('status').filter({ hasText: '42 ms' }).waitFor()
  assert.deepEqual(probes.at(-1), {
    provider_id: 'opencode_go', base_url: origin, model: 'deterministic-ui', reasoning_effort: 'medium',
  })
  await page.getByTestId('wb-nav-chat').click()
  assert.equal(await depth.inputValue(), 'medium')
  // Ordinary messages still include selection without the explicit mention.
  await input.fill('Compare the current selection')
  const post = page.waitForResponse(response => response.url().endsWith('/ui-thread/turns'))
  await input.press('Enter')
  assert.equal((await post).status(), 202)
  assert.equal(turns.length, 1)
  assert.deepEqual(turns[0].ui_context, context)
  assert.equal(turns[0].text, 'Compare the current selection')
  assert.equal(turns[0].reasoning_effort, 'medium')

  const liveDraft = page.getByTestId('wb-streaming-draft')
  emitDraft('reasoning_delta', 'Checking the selected wing.')
  emitDraft('assistant_delta', 'Live wing ')
  emitDraft('assistant_delta', '**comparison**')
  await liveDraft.getByText('Thinking', { exact: true }).waitFor()
  await liveDraft.getByText('comparison', { exact: true }).waitFor()
  assert.match(await liveDraft.textContent(), /Live wing comparison/)
  emitDraft('stream_reset')
  await liveDraft.waitFor({ state: 'detached' })
  emitDraft('assistant_delta', 'Verified wing comparison.')
  await liveDraft.getByText('Verified wing comparison.', { exact: true }).waitFor()
  emit('assistant_message', { content: 'Verified wing comparison.' })
  await liveDraft.waitFor({ state: 'detached' })
  const verifiedReply = page.getByText('Verified wing comparison.', { exact: true })
  await verifiedReply.waitFor()
  assert.equal(await verifiedReply.count(), 1)

  const beforeModel = await page.evaluate(async () => {
    const before = await window.__webvspEngine.request('GET', '/model')
    const bytes = (await (await import('/src/api/wasmEngine.ts')).captureAgentDesignSnapshot()).bytes
    const digest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
      value => value.toString(16).padStart(2, '0')).join('')
    return { before, bytes: Array.from(bytes), digest }
  })
  tool('vsp_python', {
    candidate_ref: 'candidate', snapshot_sha256: fixture.candidateHash,
    model_summary: fixture.candidateSummary, geometries: fixture.candidateGeometries,
  })
  tool('vsp_analyze', { ...fixture.baseline, artifact_ref: 'baseline-analysis' })
  tool('vsp_analyze', { ...fixture.analysis, artifact_ref: 'candidate-analysis' })
  tool('vsp_render_views', {
    view_image: { artifact_ref: 'views', name: 'engineering-views.png' },
    products: [{ artifact_ref: 'views', name: 'engineering-views.png' }],
  })
  const artifacts = exports.map(({ name, artifact_ref }) => ({ name, artifact_ref }))
  tool('vsp_analyze', { batch: [
    { analysis: 'wave_drag', digest: { native_fields: [{ name: 'WaveDrag', fields: { CDWave: .00055369, Mach: 1.6 } }] } },
    { analysis: 'blade_element', digest: { native_fields: [{ name: 'PropBEM', fields: { Num_Blade: 3, Diameter: 1.6 } }] },
      products: artifacts.filter(item => item.name.endsWith('.bem')) },
    { analysis: 'export_cad', products: artifacts.filter(item => !item.name.endsWith('.bem')) },
  ] })
  tool('vsp_trim', { report: {
    converged: false, configuration: { required_cl: .4 }, best: { alpha_deg: 3, x: [3, -6], cl: .3, log10_max_residual: -.8 },
    flow_convergence: { max_log10_residual: -.8 }, failure: { message: 'Equilibrium tolerance not reached' },
    samples: [{ x: [2, -6], alpha_deg: 2, cl: .2 }, { x: [3, -6], alpha_deg: 3, cl: .3 }],
  } }, false)
  tool('vsp_study', { report: {
    converged: true, configuration: { method: 'grid', variables: [{ parameter_ref: 'Twist', lower: -4, upper: 2, points: 8 }] },
    metric: 'ld', best: { x: [2], ld: 15.32 },
    samples: [{ x: [-4], ld: 10 }, { x: [2], ld: 15.32 }],
  } })
  await page.evaluate(async candidate => window.__webvspFileIO.put('delivered.vsp3', candidate), fixture.candidate)
  tool('workspace_save_candidate', { path: 'delivered.vsp3', durable_sha256: fixture.candidateHash, candidate_ref: 'candidate' })
  const baseCl = fixture.baseline.data.cases.find(row => row.alpha_deg === 2).cl
  const candidateCl = fixture.analysis.data.cases.find(row => row.alpha_deg === 2).cl
  tool('vsp_compare', { metrics: { CL_at_alpha_2: {
    base: baseCl, candidate: candidateCl, delta: candidateCl - baseCl, comparable: true,
  } } })
  emit('approval_requested', { approval_id: 'ui-approval', tool: 'design_candidate_apply', args: { candidate_ref: 'candidate' } })

  const ui = page.getByTestId('wb-stream')
  const delivery = ui.getByTestId('turn-deliverable')
  await ui.getByTestId('wb-approval').waitFor()
  await delivery.waitFor()
  assert.equal(await ui.getByTestId('turn-deliverable').count(), 1)
  assert.equal(await ui.locator('.wb-design-summary').count(), 1, 'Only the turn card may render engineering summary')
  const badge = delivery.locator('.wb-convergence')
  assert.match(await badge.textContent(), /Exploratory \(not standard\)/)
  await page.evaluate(async () => (await import('/src/i18n/index.ts')).useLocale.getState().setLocale('zh'))
  await badge.getByText('探索性（未达标准收敛）', { exact: false }).waitFor()
  await page.evaluate(async () => (await import('/src/i18n/index.ts')).useLocale.getState().setLocale('en'))
  assert.match(await delivery.locator('.wb-convergence').getAttribute('title'), /log10\(MaxResidual\) = -0.8.*≤ -2/)
  assert.match(await delivery.textContent(), /Equilibrium tolerance not reached/)
  assert.match(await delivery.textContent(), /CDWave.*0\.00055369/)
  assert.match(await delivery.textContent(), /\/work\/delivered\.vsp3/)
  assert.equal(await delivery.getByTestId('delivery-export').count(), 6)
  await delivery.getByTestId('delivery-preview').click()
  const reportPreview = page.getByRole('dialog', { name: 'report.md', exact: true })
  await reportPreview.getByRole('heading', { name: 'Study report', exact: true }).waitFor()
  await reportPreview.getByRole('button', { name: 'Close' }).click()
  for (const name of ['delivered.vsp3', ...exports.map(item => item.name)]) {
    const [download] = await Promise.all([
      page.waitForEvent('download'), delivery.getByTestId('delivery-export').filter({ hasText: name }).click(),
    ])
    assert.equal(download.suggestedFilename(), name)
    assert.equal(await download.failure(), null)
    const expected = exports.find(item => item.name === name)
    assert.deepEqual(await readFile(await download.path()),
      expected ? Buffer.from(expected.body) : Buffer.from(fixture.candidate, 'base64'))
  }
  assert.match(await delivery.locator('.wb-deliverable-head').textContent(), /candidate\.vsp3|Engineering deliverable|工程交付/)
  assert.ok(await delivery.getByRole('row').count() >= 2)
  assert.equal(await delivery.getByTestId('delivery-actions').count(), 1)
  const kpiText = await delivery.getByTestId('delivery-kpis').textContent()
  const expectedMaxLd = Math.max(...fixture.analysis.data.cases.map(row => Number(row.ld)))
  assert.match(kpiText, /Max L\/D/)
  if (Number.isFinite(expectedMaxLd)) {
    assert.match(kpiText, new RegExp(expectedMaxLd.toFixed(2).replace('.', '\\.')))
  } else {
    assert.match(kpiText, /Max L\/D[^]*—/)
  }
  assert.doesNotMatch(kpiText, /NaN/)
  assert.match(kpiText, /M=0\.0735/)
  await delivery.getByAltText('Native top, side, front and isometric engineering views').waitFor({ timeout: 30000 })
  await delivery.locator('.wb-evidence-image').click()
  await page.getByRole('dialog', { name: 'Native engineering views' }).waitFor()
  await page.getByRole('dialog', { name: 'Native engineering views' }).getByRole('button', { name: 'Close' }).click()
  for (const label of ['CL–α', 'CD–CL', 'Cm–α', 'Trim', 'Study', 'WaveDrag', 'Cl(y)']) {
    await delivery.getByRole('tab', { name: label, exact: true }).click()
    assert.equal(await delivery.getByRole('tabpanel').getAttribute('aria-label'), label)
  }
  const polarBest = delivery.locator('.wb-polar-best-bar')
  await polarBest.waitFor()
  const polarText = await polarBest.textContent()
  assert.match(polarText, /Best L\/D|最佳 L\/D/)
  assert.doesNotMatch(polarText, /CL —|CDtot —|L\/D —/)
  const legend = await delivery.locator('.wb-receipt-plot figcaption span').allTextContents()
  assert.ok(legend.some(text => text.startsWith('Base')))
  assert.ok(legend.some(text => text.startsWith('Candidate')))
  assert.equal(legend.some(text => /Candidate · Candidate/.test(text)), false)
  assert.equal(new Set(legend).size, legend.length, 'Cl(y) legend contains duplicate series')
  const approval = ui.getByText('Before / after · native geometry and parameter changes')
  for (let i = 0; i < 2; i++) {
    await approval.click()
    await ui.getByAltText('Candidate engineering views', { exact: true }).waitFor()
    assert.equal(await page.evaluate(() => window.__engineeringImageUrls.size), 2)
    await approval.click()
    await page.waitForFunction(() => window.__engineeringImageUrls.size === 0)
  }

  for (let i = 0; i < 2; i++) {
    await delivery.getByRole('button', { name: '3D compare' }).click()
    const banner = page.getByTestId('candidate-banner')
    await banner.waitFor()
    assert.equal(await banner.getAttribute('data-state'), 'preview')
    assert.equal(await banner.getByRole('button', { name: 'Overlay', exact: true }).getAttribute('aria-pressed'), 'true')
    await banner.getByRole('button', { name: 'Dismiss candidate preview' }).click()
    await banner.waitFor({ state: 'hidden' })
    assert.equal(await page.evaluate(() => window.__engineeringImageUrls.size), 0)
  }
  const wingChip = delivery.locator('.wb-part-chip').filter({ hasText: selected.name }).first()
  await wingChip.click()
  await waitForPage(page, async id => {
    const { useCandidateView } = await import('/src/agent/candidateView.ts')
    return useCandidateView.getState().snapshot && useCandidateView.getState().highlightGeomId === id
  }, selected.id)
  const candidatePreview = await page.evaluate(async () => {
    const { useCandidateView } = await import('/src/agent/candidateView.ts')
    const state = useCandidateView.getState()
    return { digest: state.snapshot?.snapshot_sha256, geometries: state.geometryMeshes.map(item => item.name),
      label: state.label, revision: state.revision, keys: Object.keys(state),
      hasSnapshot: !!state.snapshot, highlightGeomId: state.highlightGeomId }
  })
  assert.equal(candidatePreview.digest, fixture.candidateHash, JSON.stringify(candidatePreview))
  assert.equal(candidatePreview.geometries.length, 2)
  assert.ok(candidatePreview.geometries.includes('Tail'))
  assert.ok(['candidate', 'overlay'].includes(await page.evaluate(async () =>
    (await import('/src/agent/candidateView.ts')).useCandidateView.getState().mode)))
  const afterPreview = await page.evaluate(() => window.__webvspEngine.request('GET', '/model'))
  assert.equal(afterPreview.rev, beforeModel.before.rev)
  assert.deepEqual(afterPreview.geoms, beforeModel.before.geoms)

  // Navigate through the real Workspace dock, then reopen Agent to follow its viewer link.
  await page.getByTestId('workspace-open').click()
  await page.getByTestId('workspace-panel').waitFor()
  await page.getByTestId('agent-open').click()
  await delivery.getByTestId('delivery-actions').getByRole('button', { name: /3D Cp \/ wake/ }).click()
  await waitForPage(page, async () => {
    const { useViewer } = await import('/src/viewer/store.ts')
    return useViewer.getState().open
  })
  const viewer = await page.evaluate(async () => {
    const { useViewer } = await import('/src/viewer/store.ts')
    const { bestLdCase } = await import('/src/viewer/adb.ts')
    const state = useViewer.getState()
    return { error: state.error, cases: state.cases.length, initialCase: state.initialCase,
      best: bestLdCase(state.cases, state.polar), hasAdb: !!state.adb, hasPolar: !!state.polar }
  })
  assert.equal(viewer.error, null)
  assert.ok(viewer.hasAdb && viewer.hasPolar && viewer.cases > 0)
  assert.equal(viewer.initialCase, viewer.best)
  assert.equal(await page.evaluate(async () => (await import('/src/workspace/store.ts')).useWorkspaceFiles.getState().open), false)
  await page.evaluate(async () => (await import('/src/viewer/store.ts')).useViewer.getState().close())
  await page.screenshot({ path: screenshotPath('workbench.png'), fullPage: false })
  await delivery.screenshot({ path: screenshotPath('deliverable.png') })

  page.once('dialog', dialog => dialog.accept())
  await delivery.getByTestId('delivery-apply').click()
  await waitForPage(page, async () => {
    const { useCandidateApply } = await import('/src/agent/candidateApply.ts')
    const { useCandidateView } = await import('/src/agent/candidateView.ts')
    return !!useCandidateApply.getState().undo && useCandidateView.getState().mode === 'current'
  })
  const applied = await page.evaluate(async () => {
    const { captureAgentDesignSnapshot } = await import('/src/api/wasmEngine.ts')
    const bytes = (await captureAgentDesignSnapshot()).bytes
    const digest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
      value => value.toString(16).padStart(2, '0')).join('')
    return { digest, model: await window.__webvspEngine.request('GET', '/model') }
  })
  assert.equal(applied.model.geoms.length, 2, JSON.stringify(applied.model))
  assert.notEqual(applied.digest, beforeModel.digest)
  page.once('dialog', dialog => dialog.accept())
  await delivery.getByTestId('delivery-undo').click()
  await waitForPage(page, async () => {
    const { useCandidateApply } = await import('/src/agent/candidateApply.ts')
    const { useCandidateView } = await import('/src/agent/candidateView.ts')
    return !useCandidateApply.getState().undo && useCandidateView.getState().mode === 'current'
  })
  const restored = await page.evaluate(async () => {
    const { captureAgentDesignSnapshot } = await import('/src/api/wasmEngine.ts')
    const bytes = (await captureAgentDesignSnapshot()).bytes
    return Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
      value => value.toString(16).padStart(2, '0')).join('')
  })
  assert.equal(restored, beforeModel.digest)
  const restoredModel = await page.evaluate(() => window.__webvspEngine.request('GET', '/model'))
  assert.equal(restoredModel.geoms.length, 2)

  page.once('dialog', dialog => dialog.accept())
  await delivery.getByTestId('delivery-apply').click()
  await waitForPage(page, async () => {
    const { useCandidateApply } = await import('/src/agent/candidateApply.ts')
    const { useCandidateView } = await import('/src/agent/candidateView.ts')
    return !!useCandidateApply.getState().undo && useCandidateView.getState().mode === 'current'
  })
  await waitForPage(page, async () => (await window.__webvspEngine.request('GET', '/model')).geoms.length === 2)
  const persisted = await page.evaluate(async () => {
    const { captureAgentDesignSnapshot } = await import('/src/api/wasmEngine.ts')
    const bytes = (await captureAgentDesignSnapshot()).bytes
    const digest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
      value => value.toString(16).padStart(2, '0')).join('')
    let text = ''
    for (const byte of bytes) text += String.fromCharCode(byte)
    await window.__webvspFileIO.put('stage3-applied.vsp3', btoa(text))
    const saved = Uint8Array.from(atob(await window.__webvspFileIO.read('/work/stage3-applied.vsp3')), char => char.charCodeAt(0))
    const savedDigest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', saved)),
      value => value.toString(16).padStart(2, '0')).join('')
    return { beforeReload: await window.__webvspFileIO.stat('/work/stage3-applied.vsp3'),
      model: await window.__webvspEngine.request('GET', '/model'), digest, savedDigest }
  })
  assert.ok(persisted.beforeReload?.size > 0)
  assert.equal(persisted.model.geoms.length, 2)
  assert.equal(persisted.savedDigest, persisted.digest)
  await page.reload()
  await page.waitForFunction(() => !!window.__webvspFileIO && document.querySelector('[data-ready="1"]'))
  const persistedAfter = await page.evaluate(async () => {
    const stat = await window.__webvspFileIO.stat('/work/stage3-applied.vsp3')
    const encoded = await window.__webvspFileIO.read('/work/stage3-applied.vsp3')
    const saved = Uint8Array.from(atob(encoded), char => char.charCodeAt(0))
    const savedDigest = Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', saved)),
      value => value.toString(16).padStart(2, '0')).join('')
    const reopened = await window.__webvspIsolated.runIsolatedPython(
      { bytes: saved, name: 'persisted-workspace' }, 'pass', 'workspace-reopen')
    window.__webvspIsolated.disposeIsolatedEngines()
    return { stat, savedDigest, geometryCount: reopened.geometry_count }
  })
  assert.ok(persistedAfter.stat?.size > 0)
  assert.equal(persistedAfter.savedDigest, persisted.digest, JSON.stringify({
    before: persisted, after: persistedAfter,
  }))
  assert.equal(persistedAfter.geometryCount, 2)

  const deliveredPath = '/work/agent-delivery/delivered.vsp3'
  await input.waitFor()
  assert.equal(await depth.inputValue(), 'medium')
  await page.evaluate(async ({ candidate, deliveredPath }) => {
    const { engineMakeDir } = await import('/src/api/wasmEngine.ts')
    await engineMakeDir('/work/agent-delivery')
    await window.__webvspFileIO.put(deliveredPath, candidate)
  }, { candidate: fixture.candidate, deliveredPath })
  emit('tool_result', { tool: 'workspace_save_candidate', ok: true, data: {
    path: 'agent-delivery/delivered.vsp3', durable_sha256: fixture.candidateHash,
  } }, 'workspace-run')
  const savedCard = page.getByTestId('turn-deliverable').filter({ hasText: deliveredPath })
  await savedCard.waitFor()
  await waitForPage(page, async () => {
    const { useWorkspaceFiles } = await import('/src/workspace/store.ts')
    return useWorkspaceFiles.getState().files.some(file => file.path === '/work/agent-delivery')
  })
  assert.deepEqual(await page.evaluate(async () => {
    const { useWorkspaceFiles } = await import('/src/workspace/store.ts')
    const workspace = useWorkspaceFiles.getState()
    return { open: workspace.open, recentPaths: workspace.recentPaths,
      hasFolder: workspace.files.some(file => file.path === '/work/agent-delivery') }
  }), { open: false, recentPaths: [deliveredPath], hasFolder: true })

  const [savedDownload] = await Promise.all([
    page.waitForEvent('download'), savedCard.getByRole('button', { name: /Download file|下载文件/ }).click(),
  ])
  assert.equal(savedDownload.suggestedFilename(), 'delivered.vsp3')
  const savedBytes = await readFile(await savedDownload.path())
  assert.deepEqual(savedBytes, Buffer.from(fixture.candidate, 'base64'))
  const currentModel = await page.evaluate(() => window.__webvspEngine.request('GET', '/model'))
  const openModel = savedCard.getByRole('button', { name: /Open as live model|在实时模型中打开/ })
  const declined = page.waitForEvent('dialog')
  const click = openModel.click()
  const warning = await declined
  assert.match(warning.message(), /Unsaved changes|未保存/)
  await warning.dismiss()
  await click
  assert.deepEqual((await page.evaluate(() => window.__webvspEngine.request('GET', '/model'))).geoms, currentModel.geoms)
  page.once('dialog', dialog => dialog.accept())
  await openModel.click()
  await waitForPage(page, () => window.__webvspEngine.request('GET', '/model')
    .then(model => model.geoms.length === 2 && model.fileName.endsWith('delivered.vsp3')))
  await savedCard.getByRole('button', { name: /Locate in Workspace|在工作区定位/ }).click()
  const deliveredRow = page.getByTestId('ws-row-delivered.vsp3')
  await deliveredRow.waitFor()
  assert.equal(await deliveredRow.getAttribute('data-path'), deliveredPath)
  assert.equal(await deliveredRow.getAttribute('data-recent'), 'true')

  await page.evaluate(async () => {
    const workspace = (await import('/src/workspace/store.ts')).useWorkspaceFiles.getState()
    await window.__webvspFileIO.put(`${workspace.root}/reading.md`, btoa('# Workspace guide\n\n- Native model'))
    await workspace.refresh(true)
  })
  await page.getByTestId('ws-row-reading.md').dblclick()
  const workspacePreview = page.locator('.ws-modal').getByTestId('markdown-viewer')
  await workspacePreview.getByRole('heading', { name: 'Workspace guide', exact: true }).waitFor()
  await page.getByRole('dialog').getByRole('button', { name: 'Close', exact: true }).first().click()

  await page.getByTestId('agent-open').click()
  emit('question_requested', {
    question_id: 'mass', question: 'Design mass', unit: 'kg', required: true,
    multi_select: false, allow_custom: true,
    options: [{ id: 'small', label: '12', recommended: true }, { id: 'large', label: '20' }],
  }, 'question-run')
  await ui.getByText('Unit: kg').waitFor()
  assert.equal(await ui.getByRole('radio', { checked: true }).count(), 0)
  await ui.getByRole('button', { name: 'Use recommended values' }).click()
  assert.equal(await ui.getByRole('radio', { checked: true }).inputValue(), 'small')
  assert.equal(answers.length, 0)
  await ui.getByTestId('wb-question-submit').click()
  await ui.getByTestId('wb-answer-note').waitFor()
  assert.deepEqual(answers.map(answer => answer.selected), [['small']])
  const recoveryCard = title => ui.getByTestId('error-recovery-card').filter({ hasText: title })
  emit('error', { code: 'PROVIDER_PAYMENT_REQUIRED', provider_http_status: 402 }, 'payment-run')
  const payment = recoveryCard('Model account requires payment')
  await payment.getByRole('button', { name: 'Open Provider settings' }).click()
  await page.getByTestId('provider-card').waitFor()
  await page.getByTestId('wb-nav-chat').click()

  emit('task_suspended', { code: 'HOST_OFFLINE', status: 'waiting_browser' }, 'offline-run')
  const offline = recoveryCard('Browser engine disconnected')
  await offline.waitFor()
  const beforeReconnect = sockets.length
  sockets.at(-1).close()
  await offline.getByRole('button', { name: 'Reconnect browser engine' }).click()
  await offline.getByRole('status').waitFor()
  assert.equal(sockets.length, beforeReconnect + 1)

  emit('task_suspended', { code: 'TOOL_BUDGET', status: 'paused' }, 'budget-run')
  await recoveryCard('Task budget exhausted').getByRole('button', { name: 'Use Standard and narrow the scope' }).click()
  assert.equal(await depth.inputValue(), 'low')
  assert.match(await input.inputValue(), /Check the remaining budget/)
  assert.equal(turns.length, 1)
  await input.fill('')

  emit('tool_result', { tool: 'vsp_analyze', ok: true, data: {
    digest: { convergence_hint: { status: 'unconverged' } },
  } }, 'convergence-run')
  await recoveryCard('Standard convergence not reached').getByRole('button', { name: 'Retry with VLM' }).click()
  assert.match(await input.inputValue(), /same frozen model and conditions/)
  assert.equal(turns.length, 1)
  await input.fill('')

  emit('tool_result', { tool: 'vsp_analyze', ok: false, data: { code: 'WASM_OOM' } }, 'memory-run')
  await recoveryCard('Browser solver ran out of memory').waitFor()
  await page.evaluate(async () => (await import('/src/i18n/index.ts')).useLocale.getState().setLocale('zh'))
  await recoveryCard('浏览器求解内存不足').getByRole('button', { name: '预填重试建议' }).click()
  assert.match(await input.inputValue(), /把分析拆成单项顺序运行/)
  assert.equal(turns.length, 1)
  await page.evaluate(async () => (await import('/src/i18n/index.ts')).useLocale.getState().setLocale('en'))
  emit('user_message', { text: 'Review the sizing assumptions' }, 'trace-second')
  emit('model_step', { title: 'Trace fixture', prompt_tokens: 100, completion_tokens: 40,
    cached_tokens: 80, duration_ms: 86 }, 'trace-second')
  await page.getByTestId('wb-nav-trace').click()
  const trace = page.getByTestId('wb-trace-panel')
  await trace.getByText('80%', { exact: true }).waitFor()
  assert.equal(await trace.getByTestId('wb-trace-telemetry').locator('dt').count(), 4)
  await trace.getByTestId('wb-trace-filter-solver').click()
  await trace.getByTestId('wb-trace-step').first().click()
  await trace.getByTestId('wb-trace-payload').getByRole('button', { name: 'Raw JSON' }).click()
  await trace.getByTestId('wb-trace-payload').getByText(/vsp_analyze/).waitFor()
  await trace.getByTestId('wb-trace-filter-all').click()
  assert.equal(await trace.locator('.wb-trace-turn').count(), 2)
  await trace.getByTestId('wb-trace-latest').click()
  assert.equal(await trace.locator('.wb-trace-turn').count(), 1)
  const download = page.waitForEvent('download')
  await trace.getByTestId('wb-trace-export').click()
  assert.equal((await download).suggestedFilename(), 'webvsp-trace-ui-thread.json')
  await page.getByTestId('wb-nav-chat').click()
  await page.getByTestId('wb-session-tokens').filter({ hasText: /^140 tokens$/ }).waitFor()
  await setLocale('zh')
  await page.getByTestId('wb-nav-trace').click()
  await trace.getByText('Token 用量', { exact: true }).waitFor()
  await trace.getByText('第 2 轮', { exact: true }).waitFor()
  await trace.locator('.wb-trace-kind').filter({ hasText: /^模型$/ }).waitFor()
  await page.getByTestId('wb-nav-chat').click()
  const task = { id: 'ui-layout-task', thread_id: thread.id, version: 1, status: 'active', objective: 'Inspect wing',
    budget: { analysis_limit: 5, analysis_used: 0 }, updated_at: new Date().toISOString() }
  emit('run_state', { status: 'running' }, 'layout-run')
  emit('task_progress', { task: { ...task, stages: [] } }, 'layout-run')
  await page.getByTestId('composer-status').filter({ hasText: /^运行中$/ }).waitFor()
  assert.equal(await page.getByTestId('task-progress').count(), 0)
  emit('task_progress', { task: { ...task, stages: [{ content: '回读模型', status: 'in_progress' }] } }, 'layout-run')
  const dockedTask = page.locator('.wb-docked-task').getByTestId('task-progress')
  await dockedTask.getByText('任务清单', { exact: true }).waitFor()
  await dockedTask.getByText('回读模型', { exact: true }).waitFor()
  emit('run_state', { status: 'paused' }, 'layout-run')
  await page.locator('.wb-resume-bar').getByTestId('wb-resume').filter({ hasText: /^继续$/ }).waitFor()
  assert.equal(await header.getByTestId('wb-resume').count(), 0)
  assert.deepEqual(pageErrors, [], 'Browser page errors must stay empty')
  const fatalConsoleErrors = consoleErrors.filter(message =>
    !message.includes("ws://127.0.0.1:8765/ws/host") &&
    !message.includes('Failed to load resource: net::ERR_CONNECTION_REFUSED'))
  assert.deepEqual(fatalConsoleErrors, [], 'Unexpected browser console errors')
  const frameStart = await page.evaluate(() => window.__webvspFrameCount)
  await page.waitForTimeout(1200)
  const idleFrames = await page.evaluate(start => window.__webvspFrameCount - start, frameStart)
  assert.ok(idleFrames < 20, `Viewport kept rendering while idle: ${idleFrames} frames / 1.2s`)

  await page.screenshot({ path: screenshotPath('engineering-ui.png'), fullPage: false })
  const evidence = {
    fixture: {
      base_sha256: fixture.baseHash, candidate_sha256: fixture.candidateHash,
      product_names: fixture.products.map(product => product.name),
    },
    single_deliverable_card: true,
    plot_tabs: 7,
    elapsed_ms: Math.round(performance.now() - start),
    sse_deliverable: true,
    sse_streaming_draft_reset_and_final: true,
    lazy_dock_panels: lazyPanels.map(([, panel]) => panel),
    reasoning_effort: { default: 'none', sent: turns[0].reasoning_effort, persisted: true, fixed_provider: fixed },
    overlay_repeated_open_close: true,
    exploratory_badge: true,
    retained_trim_evidence: true,
    approval_image_urls_revoked: true,
    verified_downloads: ['delivered.vsp3', ...exports.map(item => item.name)],
    lightbox: true,
    candidate_focus: true,
    preview_no_live_mutation: true,
    browser_context: context,
    live_selection_sync: liveContextSync,
    viewer,
    apply_undo: true,
    workspace_reload: true,
    workspace_sse_refresh: true,
    workspace_delivery_open_locate_download: true,
    persisted_native_geometry_count: persistedAfter.geometryCount,
    recommended_question_explicit_submit: true,
    aerospace_starters: 5,
    cad_header_px: 36,
    header_bounds: bounds,
    localized_trace: true,
    hidden_empty_task_and_localized_checklist: true,
    resume_in_composer: true,
    scoped_session_tokens: 140,
    markdown: { semantic_render: true, raw_toggle: true, skill_reference: true,
      workspace_preview: true, report_preview: true, knowledge_preview: true, escape_and_backdrop: true },
    thread_search_and_new: true,
    grouped_composer_and_live_selection: true,
    trace_waterfall_filters_payload_export: true,
    settings: { tabs: 3, providers: 8, provider_switched: !fixed, embedder_dim: 1024, permission_domains: 4 },
    resource_panel: {
      tabs: 3,
      assets_tab_removed: true,
      edited_memory_approval: true,
      builtin_skills: 4,
      builtin_actions_absent: true,
      archived_skills_hidden: true,
      custom_skill_lifecycle: true,
      direct_memory_add: true,
      grants_revoke: true,
      reference_sources_readonly: true,
    },
    localized_recovery_actions: ['provider', 'reconnect', 'standard', 'vlm', 'wasm_memory'],
    browser_page_errors: pageErrors,
    browser_console_errors: fatalConsoleErrors,
    optional_agent_backend_offline_events: consoleErrors.length - fatalConsoleErrors.length,
    idle_frames_1_2s: idleFrames,
    scope: 'Real native model, VSPAERO and four-view products with disposable artifact routes.',
  }
  await writeFile(evidencePath, JSON.stringify(evidence, null, 2))
  console.log(JSON.stringify(evidence))
} finally {
  try {
    await browser?.close()
  } finally {
    for (const response of sseClients) response.end()
    liveSse?.close()
    await server?.close()
  }
}
