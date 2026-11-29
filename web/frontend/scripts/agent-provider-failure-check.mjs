// Probe the actual LangChain failure path on an empty fixed-provider deployment.
// Historical (2026-11-28): this probe targets the pay-as-you-go route and expects HTTP 402.
// The current fixed route is .../inference/go/openai/v1, where it may succeed instead.
import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'

const output = process.argv[2]
const origin = new URL(process.env.WEBVSP_TEST_DEPLOYED_ORIGIN)
assert.ok(output && origin.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(origin.hostname) &&
  origin.port && origin.port !== '8090' && origin.href === `${origin.origin}/`,
'Provide a new evidence path and an isolated loopback origin, never 8090')
const api = async (path, body) => {
  const response = await fetch(origin.origin + path, { redirect: 'error', signal: AbortSignal.timeout(10_000),
    ...(body === undefined ? {} : { method: 'POST', body: JSON.stringify(body), headers: { 'content-type': 'application/json' } }) })
  assert.ok(response.ok, `${path}: HTTP ${response.status}`)
  return response.json()
}
const provider = await api('/api/agent3/provider')
assert.equal(provider.fixed, true)
assert.equal(provider.base_url, 'https://opencode.ai/inference/openai/v1')
assert.equal(provider.model, 'deepseek-v4.1-flash')
assert.equal((await api('/api/health')).host, false)
assert.deepEqual(await api('/api/projects'), [])
const project = await api('/api/projects', { name: 'Disposable provider failure evidence' })
const thread = await api('/api/agent3/threads', { project_id: project.id })
const threadPath = `/api/agent3/threads/${thread.id}`
const { run } = await api(`${threadPath}/turns`, { text: 'Reply OK without tools.' })
const runPath = `/api/agent3/runs/${run.id}`
let result
for (let i = 0; i < 60; i++) {
  result = await api(runPath)
  if (['failed', 'done', 'cancelled'].includes(result.status)) break
  await new Promise(resolve => setTimeout(resolve, 500))
}
assert.equal(result.status, 'failed', 'This check specifically requires a provider payment failure')
const events = (await api(threadPath)).events.filter(event => event.run_id === run.id)
const failures = events.filter(event => event.type === 'error')
assert.equal(failures.length, 1)
const failure = failures[0].payload
assert.equal(failure.code, 'PROVIDER_PAYMENT_REQUIRED')
assert.equal(failure.provider_http_status, 402)
assert.equal(failure.message, result.error)
const toolCalls = events.filter(event => event.type === 'tool_call').length
assert.equal(toolCalls, 0)
assert.ok(!events.some(event => event.type === 'assistant_message'))
const audit = await api(`${runPath}/audit`)
assert.equal(audit.recorded, true)
const starts = audit.items.filter(event => event.kind === 'model_started')
const ends = audit.items.filter(event => event.kind === 'model_finished')
assert.equal(starts.length, 1)
assert.equal(ends.length, 1)
assert.equal(ends[0].metadata.invocation_id, starts[0].metadata.invocation_id)
assert.equal(ends[0].metadata.http_status, 402)
assert.equal(ends[0].metadata.ok, false)
assert.ok(!JSON.stringify({ result, events, audit }).includes('opencode.ai/console'))
const report = { status: result.status, failure, model_attempts: starts.length, tool_calls: toolCalls }
await writeFile(output, JSON.stringify(report, null, 2) + '\n', { flag: 'wx' })
console.log(JSON.stringify(report))
