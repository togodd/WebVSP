/// <reference lib="webworker" />
import { handlePythonMessage } from '../../python/pythonWorker'

const scope = self as unknown as DedicatedWorkerGlobalScope

// CSP is the network boundary. Remove persistent storage and same-origin side
// channels as well, including prototype access via Python's js module. Fail
// closed if a browser exposes one of these capabilities but cannot seal it.
function denyCapability(object: object, name: string) {
  const chain: object[] = []
  for (let item: object | null = object; item; item = Object.getPrototypeOf(item)) chain.push(item)
  for (const item of chain) {
    const property = Object.getOwnPropertyDescriptor(item, name)
    if (property) {
      if (!property.configurable) {
        if ('value' in property && property.value === undefined && !property.writable) continue
        throw new Error(`Cannot restrict sandbox capability: ${name}`)
      }
      Object.defineProperty(item, name, { value: undefined, writable: false, configurable: false })
    }
  }
  if (!Object.hasOwn(object, name)) Object.defineProperty(object, name, { value: undefined, writable: false, configurable: false })
}

type CspDiagnostic = {
  probe_url?: string
  asset_url?: string
  effective_directive?: string
  blocked_uri?: string
  disposition?: string
  response_status?: number
}

function sandboxFailure(code: string, message: string, next_action: string, diagnostic: CspDiagnostic) {
  return Object.assign(new Error(message), {
    code, stage: 'sandbox_init', retryable: false, effect_state: 'no_change',
    solver_launches: 0, solver_usage_verified: true,
    python_executions: 0, python_usage_verified: true,
    next_action, diagnostic,
  })
}

let violation: SecurityPolicyViolationEvent | undefined
scope.addEventListener('securitypolicyviolation', event => {
  violation ??= event as SecurityPolicyViolationEvent
})

function rootPath() {
  const path = scope.location.pathname
  const index = path.indexOf('/assets/')
  return index < 0 ? '/' : path.slice(0, index + 1)
}

async function verifyCsp() {
  const probe = new URL('__sandbox_network_probe__', scope.location.href)
  let response: Response | undefined
  try {
    response = await fetch(probe, { cache: 'no-store', credentials: 'omit' })
  } catch {
    // A thrown fetch is ambiguous until a CSP violation event proves the cause.
  }
  // CSP reports are delivered in a task after the blocked fetch rejects.
  await new Promise(resolve => setTimeout(resolve, 50))
  const directive = String(violation?.effectiveDirective || violation?.violatedDirective || '')
  const diagnostic: CspDiagnostic = {
    probe_url: probe.href,
    ...(violation ? {
      effective_directive: directive || 'unknown',
      blocked_uri: String(violation.blockedURI || '').slice(0, 300),
      disposition: String(violation.disposition || ''),
    } : {}),
    ...(response ? { response_status: response.status } : {}),
  }
  if (response) {
    throw sandboxFailure(
      'CSP_MISSING',
      'Python sandbox CSP is missing: the probe request reached the network instead of being blocked.',
      'Serve the sandbox worker with the documented Content-Security-Policy and reload; do not run user Python.',
      diagnostic,
    )
  }
  if (!violation || !directive.includes('connect-src')) {
    throw sandboxFailure(
      'CSP_UNVERIFIED',
      'Python sandbox CSP could not be verified: the probe failed without a securitypolicyviolation event.',
      'Check the Worker response CSP and network state, then reload. User Python stays disabled until a policy refusal is observable.',
      diagnostic,
    )
  }
  // A verified policy must still allow the local Pyodide assets it needs.
  const asset = new URL(`${rootPath()}pyodide/pyodide-lock.json`, scope.location.origin)
  let assetResponse: Response
  try {
    assetResponse = await fetch(asset, { cache: 'no-store', credentials: 'omit' })
  } catch (error) {
    throw sandboxFailure(
      'CSP_ASSET_UNAVAILABLE',
      'Python sandbox CSP is present but the allowed Pyodide asset could not be loaded.',
      'Verify the same-origin /pyodide assets and the CSP connect-src allowlist, then reload.',
      { ...diagnostic, asset_url: asset.href },
    )
  }
  if (!assetResponse.ok) {
    throw sandboxFailure(
      'CSP_ASSET_UNAVAILABLE',
      `Python sandbox CSP allowed path returned HTTP ${assetResponse.status} for a required Pyodide asset.`,
      'Verify the same-origin /pyodide assets and the CSP connect-src allowlist, then reload.',
      { ...diagnostic, asset_url: asset.href, response_status: assetResponse.status },
    )
  }
}

let restricted: Promise<void> | undefined
async function restrict() {
  for (const name of ['indexedDB', 'caches', 'BroadcastChannel', 'SharedWorker', 'Worker', 'WebSocket', 'EventSource']) denyCapability(scope, name)
  for (const name of ['storage', 'locks', 'serviceWorker', 'storageBuckets']) denyCapability(scope.navigator, name)
  await verifyCsp()
}

scope.onmessage = event => {
  void (restricted ??= restrict()).then(() => handlePythonMessage(event), error => {
    scope.postMessage({
      type: 'failed',
      error: error instanceof Error ? error.message : String(error),
      ...(error && typeof error === 'object' ? {
        code: (error as { code?: string }).code,
        stage: (error as { stage?: string }).stage,
        retryable: (error as { retryable?: boolean }).retryable,
        effect_state: (error as { effect_state?: string }).effect_state,
        solver_launches: (error as { solver_launches?: number }).solver_launches,
        solver_usage_verified: (error as { solver_usage_verified?: boolean }).solver_usage_verified,
        python_executions: (error as { python_executions?: number }).python_executions,
        python_usage_verified: (error as { python_usage_verified?: boolean }).python_usage_verified,
        next_action: (error as { next_action?: string }).next_action,
        diagnostic: (error as { diagnostic?: unknown }).diagnostic,
      } : {}),
    })
    scope.close()
  })
}
