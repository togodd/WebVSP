/// <reference lib="webworker" />
// This entry is served with a restrictive CSP by Vite/nginx/the static-host SW.
// Fail closed if the host did not install the policy. No model code runs first.
self.onmessage = async event => {
  self.onmessage = null
  try {
    let blocked = false
    try { await fetch(new URL('__webvsp_sandbox_network_probe__', self.location.origin), { cache: 'no-store' }) }
    catch { blocked = true }
    if (!blocked) throw new Error('Sandbox network policy missing; isolated Python is unavailable on this host')
    const module = await import('./pythonWorker')
    module.handlePythonMessage(event)
  } catch (error) {
    self.postMessage({ type: 'failed', error: error instanceof Error ? error.message : String(error) })
  }
}
