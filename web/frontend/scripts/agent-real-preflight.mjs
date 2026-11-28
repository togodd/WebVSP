// Validate the real provider through the disposable Agent itself, before launching Chromium.
export const REAL_PROVIDER = Object.freeze({
  model: 'deepseek-v4.1-flash',
  // The OpenCode Go allowance route; it needs the x-opencode-session header that
  // Agent 3 already sends. The pay-as-you-go route is a separate, billed endpoint.
  base_url: 'https://opencode.ai/inference/go/openai/v1',
})

export async function realProviderPreflight(origin, { fetcher = fetch } = {}) {
  const identity = { ...REAL_PROVIDER }
  try {
    const response = await fetcher(`${origin}/api/agent3/provider/test`, {
      method: 'POST', headers: { 'content-type': 'application/json' }, body: '{}',
      redirect: 'error', signal: AbortSignal.timeout(30_000),
    })
    const body = await response.json()
    if (response.ok && body?.ok === true && body.model === identity.model && body.content?.trim()) {
      return { ...identity, status: 'ready' }
    }
    const detail = typeof body?.detail === 'string' ? body.detail : ''
    const payment = response.status === 402 || (response.status === 502 &&
      ((body?.detail?.code === 'PROVIDER_PAYMENT_REQUIRED' && body.detail.provider_http_status === 402) ||
        /\bHTTP\s+402\b|\bError code:\s*402\b/i.test(detail)))
    return { ...identity, status: 'blocked', reason: payment ? 'provider_payment_required' : 'provider_preflight_failed',
      agent_http_status: response.status, ...(payment ? { provider_http_status: 402 } : {}) }
  } catch {
    return { ...identity, status: 'blocked', reason: 'provider_preflight_unavailable' }
  }
}
