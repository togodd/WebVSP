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

let restricted: Promise<void> | undefined
async function restrict() {
  for (const name of ['indexedDB', 'caches', 'BroadcastChannel', 'SharedWorker', 'Worker', 'WebSocket', 'EventSource']) denyCapability(scope, name)
  for (const name of ['storage', 'locks', 'serviceWorker', 'storageBuckets']) denyCapability(scope.navigator, name)
  // The allowlist contains only Pyodide assets. A missing server/SW policy must
  // never silently turn this same-origin Worker into a backend client.
  try {
    await fetch(new URL('__sandbox_network_probe__', scope.location.href), { cache: 'no-store' })
  } catch { return }
  throw new Error('Python sandbox CSP is missing; refusing to execute code')
}

scope.onmessage = event => {
  void (restricted ??= restrict()).then(() => handlePythonMessage(event), error => {
    scope.postMessage({ type: 'failed', error: error instanceof Error ? error.message : String(error) })
    scope.close()
  })
}
