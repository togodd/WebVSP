import type { WorkerRequest, WorkerResponse } from '../isolated/types'

const parentOrigin = new URLSearchParams(location.hash.slice(1)).get('parent')
let active: Worker | undefined
// A same-origin deployment is never allowed to execute model-supplied Python.
if (parentOrigin && new URL(parentOrigin).origin === parentOrigin && parentOrigin !== location.origin && parent !== window) {
  const role = await fetch(new URL('sandbox-role', location.href), { credentials: 'omit' }).then(r => r.ok ? r.text() : '')
  if (role !== 'webvsp-static-sandbox-v1') throw new Error('Sandbox must run on its dedicated static origin')
  const send = (response: WorkerResponse) => parent.postMessage({ channel: 'webvsp-sandbox', response }, parentOrigin)
  window.addEventListener('message', event => {
    if (event.source !== parent || event.origin !== parentOrigin || event.data?.channel !== 'webvsp-sandbox' || active) return
    const request = event.data.request as WorkerRequest
    if (!crossOriginIsolated) { send({ error: 'Sandbox origin requires cross-origin isolation' }); return }
    if (request?.kind !== 'python' || !(request.bytes instanceof Uint8Array) || typeof request.script !== 'string' || request.script.length > 128_000) {
      send({ error: 'Invalid isolated Python request' }); return
    }
    active = new Worker(new URL('../isolated/worker.ts', import.meta.url), { type: 'module' })
    active.onmessage = ({ data }: MessageEvent<WorkerResponse>) => { send(data); active?.terminate() }
    active.onerror = () => { send({ error: 'Sandbox native Worker failed' }); active?.terminate() }
    // Caller cannot redirect engine/runtime assets to a privileged origin.
    active.postMessage({ ...request, assets: new URL('./', location.href).href }, [request.bytes.buffer])
  })
  parent.postMessage({ channel: 'webvsp-sandbox', ready: true }, parentOrigin)
}
