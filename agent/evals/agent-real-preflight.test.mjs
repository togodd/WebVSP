import assert from 'node:assert/strict'
import test from 'node:test'
import { realProviderPreflight } from './agent-real-preflight.mjs'

const origin = 'http://127.0.0.1:18888'
const check = (status, body) => realProviderPreflight(origin, {
  fetcher: async (url, opts) => {
    assert.equal(url, `${origin}/api/agent3/provider/test`)
    assert.equal(opts.redirect, 'error')
    assert.deepEqual(JSON.parse(opts.body), {})
    return Response.json(body, { status })
  },
})

test('ready requires a response from the fixed model', async () => {
  assert.equal((await check(200, { ok: true, model: 'deepseek-v4.1-flash', content: 'pong' })).status, 'ready')
  for (const model of ['other', '', null]) {
    assert.equal((await check(200, { ok: true, model, content: 'pong' })).status, 'blocked')
  }
})

test('payment failure preserves status but discards the provider message', async () => {
  const detail = 'HTTP 402: Insufficient balance. Private provider details.'
  const result = await check(502, { detail })
  assert.equal(result.reason, 'provider_payment_required')
  assert.equal(result.provider_http_status, 402)
  assert.equal(result.agent_http_status, 502)
  assert.ok(!JSON.stringify(result).includes('Private'))
  assert.equal((await check(502, { detail: { code: 'PROVIDER_PAYMENT_REQUIRED', provider_http_status: 402 } })).reason,
    'provider_payment_required')
  assert.equal((await check(502, { detail: 'HTTP 429: rate limited' })).reason, 'provider_preflight_failed')
})

test('network failure is recorded without the exception text', async () => {
  const result = await realProviderPreflight(origin, { fetcher: async () => { throw new Error('private') } })
  assert.equal(result.reason, 'provider_preflight_unavailable')
  assert.ok(!JSON.stringify(result).includes('private'))
})
