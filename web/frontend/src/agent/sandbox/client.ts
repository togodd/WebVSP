import type { IsolatedPythonResult, Snapshot, WorkerOptions, WorkerRequest, WorkerResponse } from '../isolated/types'

/** Disposable cross-origin document owns both Python and the native engine.
 * Removing it on cancellation also destroys its descendants. No SAB or live FS
 * crosses this boundary; only frozen input/output bytes do.
 */
export function runSandboxPython(snapshot: Snapshot, script: string, options: WorkerOptions & { origin?: string } = {}): Promise<IsolatedPythonResult> {
  return new Promise((resolve, reject) => {
    options.signal?.throwIfAborted()
    if (!script.trim() || script.length > 128_000) throw new Error('Python script must contain 1–128000 characters')
    const configured = options.origin ?? import.meta.env.VITE_WEBVSP_SANDBOX_ORIGIN
    const target = new URL(configured || `${location.protocol}//${location.hostname}:${Number(location.port || (location.protocol === 'https:' ? 443 : 80)) + 1}`)
    if (target.origin === location.origin || !['http:', 'https:'].includes(target.protocol)) throw new Error('Python sandbox requires a separate HTTP origin')
    const frame = document.createElement('iframe')
    frame.hidden = true
    frame.allow = 'cross-origin-isolated'
    frame.referrerPolicy = 'no-referrer'
    const url = new URL('sandbox.html', target)
    url.hash = new URLSearchParams({ parent: location.origin }).toString()
    frame.src = url.href
    let settled = false
    let sent = false
    const finish = (error?: unknown, result?: IsolatedPythonResult) => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      window.removeEventListener('message', message)
      options.signal?.removeEventListener('abort', aborted)
      frame.remove()
      error ? reject(error) : resolve(result!)
    }
    const aborted = () => finish(options.signal?.reason ?? new DOMException('Sandbox cancelled', 'AbortError'))
    const message = (event: MessageEvent) => {
      if (event.source !== frame.contentWindow || event.origin !== target.origin || !event.data || event.data.channel !== 'webvsp-sandbox') return
      if (event.data.ready && !sent) {
        sent = true
        const bytes = new Uint8Array(snapshot.bytes)
        const request: WorkerRequest = { kind: 'python', bytes, name: snapshot.name, script, assets: new URL('./', url).href }
        frame.contentWindow!.postMessage({ channel: 'webvsp-sandbox', request }, target.origin, [bytes.buffer])
      } else if (event.data.response) {
        const response = event.data.response as WorkerResponse
        if ('error' in response) finish(new Error(response.error))
        else if ('python' in response.result) finish(undefined, response.result as IsolatedPythonResult)
        else finish(new Error('Invalid isolated Python response'))
      }
    }
    const timer = setTimeout(() => finish(new Error(sent ? 'Isolated Python deadline exceeded; candidate discarded' : 'Python sandbox origin unavailable')), options.timeoutMs ?? 120_000)
    window.addEventListener('message', message)
    options.signal?.addEventListener('abort', aborted, { once: true })
    frame.onerror = () => finish(new Error('Python sandbox failed to load'))
    document.body.append(frame)
  })
}
