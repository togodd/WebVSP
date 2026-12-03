import PRELUDE from './legacyBridge.py?raw'
/**
 * The page side of the host bridge: run API calls the agent asks for.
 *
 * The page owns the engine and the Python bridge. This module connects to the
 * agent backend over a WebSocket and executes each requested `vsp.*` call in the
 * existing Python session, so the agent operates the same model the user sees.
 */
import { runInConsole } from '../python/pythonConsole'
import { getEngineSessionId } from '../api/wasmEngine'
import { runEngineeringRead } from './engineeringBridge'
import { GEOMETRY_INSPECT_V1_ROUTE } from './geometryInspect'
import { runAgentAnalysis } from './analysisBridge'
import { runAgentDesign } from './designBridge'
import { runAgentWorkspace, type BrowserRunTarget } from './workspaceBridge'
import { useAgent } from './store'
import { agentBase } from './api'
import { BridgeScheduler, bridgeLane } from './bridgeScheduler'

export interface BridgeOptions {
  url?: string
}

let reconnectActiveBridge: (() => void) | undefined
export function reconnectAgentBridge(): void {
  reconnectActiveBridge?.()
}

/** Execute one API call in the page's Python session and return its value. */
async function runBridgeCall(api: string, args: Record<string, unknown>): Promise<unknown> {
  const literal = JSON.stringify(args).replace(/'''/g, "\\'\\'\\'")
  const code = [
    PRELUDE,
    `__bridge_result = __bridge(${JSON.stringify(api)}, json.loads(r'''${literal}'''))`,
    '__bridge_result',
  ].join('\n')
  const run = await runInConsole(code)
  if (!run.ok) throw new Error(run.error ?? 'python failed')
  const match = run.value.match(/\{[\s\S]*\}/)
  if (!match) throw new Error(`unexpected bridge output: ${run.value.slice(0, 120)}`)
  const reply = JSON.parse(match[0]) as { ok: boolean; value?: unknown; error?: string }
  if (!reply.ok) throw new Error(reply.error ?? 'bridge call failed')
  return reply.value
}

/** Connect the page to the agent backend and serve its API calls until disposed. */
export function startAgentBridge(options: BridgeOptions = {}): () => void {
  const url = options.url ?? defaultSocketUrl()
  let closed = false
  let socket: WebSocket | null = null
  let retry: ReturnType<typeof setTimeout> | undefined

  const scheduler = new BridgeScheduler()
  const controllers = new Set<AbortController>()

  const open = () => {
    if (closed) return
    const connection = new WebSocket(url)
    socket = connection
    connection.onopen = () => {
      connection.send(JSON.stringify({ type: 'hello', session_id: getEngineSessionId(), runtime: { engine: 'webvsp' } }))
    }
    // Live writes cannot be rolled back by cancelling their transport. Isolated
    // operations can be terminated because they never own the page model.
    const queued = new Map<string, { cancelled: boolean; controller: AbortController; isolated: boolean }>()
    const cancelledReceipt = {
      ok: false, code: 'CANCELLED', effect_state: 'no_change', message: 'The browser call was cancelled.',
    }
    connection.onmessage = async (event) => {
      const receivedAt = performance.now()
      let message: { type?: string; id?: string; api?: string; expires_at_ms?: number; measure_bridge?: boolean; args?: Record<string, unknown> }
      try {
        message = JSON.parse(String(event.data))
      } catch {
        return
      }
      if (!message || typeof message !== 'object' || Array.isArray(message)) return
      if (typeof message.id !== 'string' || !message.id) return
      if (message.type === 'cancel') {
        const request = queued.get(message.id)
        if (request) {
          request.cancelled = true
          if (request.isolated) request.controller.abort()
        }
        return
      }
      if (typeof message.api !== 'string' || !message.api || queued.has(message.id)) return
      const { api, id, expires_at_ms } = message
      // Convert the wire timestamp once; subsequent queue time uses a monotonic clock.
      const deadline = typeof expires_at_ms === 'number' && Number.isSafeInteger(expires_at_ms)
        ? performance.now() + (expires_at_ms - Date.now()) : undefined
      const request = { cancelled: false, controller: new AbortController(), isolated: bridgeLane(api) === 'isolated' }
      controllers.add(request.controller)
      queued.set(id, request)
      const measured = message.measure_bridge === true
      let startedAt: number | undefined, finishedAt: number | undefined
      const directRead = api === 'engineering_model_inspect' || api === 'engineering_geometry_inspect' || api === GEOMETRY_INSPECT_V1_ROUTE
      const native = measured && directRead ? { native_jobs: 0, native_wait_ms: 0 } : undefined
      const send = (value: Record<string, unknown>) => {
        if (connection.readyState !== WebSocket.OPEN) return
        if (measured) value.bridge_metrics = {
          browser_queue_ms: (startedAt ?? performance.now()) - receivedAt,
          ...(startedAt !== undefined ? { browser_execute_ms: (finishedAt ?? performance.now()) - startedAt } : {}),
          ...native,
        }
        connection.send(JSON.stringify(value))
      }
      const scoped = api.startsWith('agent_workspace_') || api === 'agent_operation_get_receipt' || api.startsWith('engineering_')
      try {
        const value = await scheduler.run(api, async () => {
          if (closed || socket !== connection || connection.readyState !== WebSocket.OPEN) throw new Error('Browser connection closed')
          if (request.cancelled || (deadline !== undefined && performance.now() >= deadline)) {
            return {
              ok: false, code: request.cancelled ? 'CANCELLED' : 'HOST_TIMEOUT', effect_state: 'no_change',
              message: request.cancelled ? 'The browser call was cancelled before execution.' : 'The browser call expired before execution.',
            }
          }
          startedAt = performance.now()
          const { __target, ...args } = message.args ?? {}
          if (!scoped) return runBridgeCall(api, args)
          const target = __target as BrowserRunTarget | undefined
          if (!target || target.session_id !== getEngineSessionId() || target.project_id !== useAgent.getState().projectId || !/^run_[a-f0-9]{16}$/.test(target.run_id)) {
            return { ok: false, code: 'WORKSPACE_MISMATCH', message: 'Run is not bound to this browser project.' }
          }
          if (api.startsWith('engineering_design_')) return runAgentDesign(api, target, args, request.controller.signal, progress => {
            if (!request.cancelled && socket === connection && connection.readyState === WebSocket.OPEN)
              connection.send(JSON.stringify({ type: 'progress', id, progress }))
          })
          if (api.startsWith('engineering_analysis_')) return runAgentAnalysis(api, target, args)
          return api.startsWith('engineering_') ? runEngineeringRead(api, target, args, native) : runAgentWorkspace(api, target, args)
        })
        finishedAt = performance.now()
        // Legacy callers expect a scalar or a transport error, not a scoped receipt.
        if (!scoped && startedAt === undefined) {
          const rejected = value as { message: string }
          send({ id, ok: false, error: rejected.message })
        } else send({ id, ok: true, value: request.isolated && request.controller.signal.aborted ? cancelledReceipt : value })
      } catch (error) {
        finishedAt = performance.now()
        // A thrown plain object must not reach the agent as "[object Object]".
        const message = error instanceof Error ? error.message
          : typeof error === 'string' ? error
            : (() => { try { return JSON.stringify(error) } catch { return String(error) } })()
        if (request.isolated && request.controller.signal.aborted) {
          send({ id, ok: true, value: cancelledReceipt })
        } else if (scoped) {
          const code = (error as { code?: string } | null)?.code ?? 'BROWSER_TOOL_FAILED'
          send({ id, ok: true, value: { ok: false, code, message, operation_ref: (error as { operation_ref?: string } | null)?.operation_ref } })
        } else send({ id, ok: false, error: message })
      } finally {
        queued.delete(id)
        controllers.delete(request.controller)
      }
    }
    connection.onclose = () => {
      for (const request of queued.values()) if (request.isolated) request.controller.abort()
      if (socket !== connection) return
      socket = null
      if (!closed) retry = setTimeout(open, 2000)
    }
    connection.onerror = () => connection.close()
  }

  const reconnect = () => {
    if (closed || socket !== null) return
    clearTimeout(retry)
    open()
  }
  reconnectActiveBridge = reconnect
  open()
  return () => {
    closed = true
    if (reconnectActiveBridge === reconnect) reconnectActiveBridge = undefined
    if (retry) clearTimeout(retry)
    for (const controller of controllers) controller.abort()
    socket?.close()
  }
}

function defaultSocketUrl(): string {
  const base = new URL(agentBase(), window.location.href)
  base.protocol = base.protocol === 'https:' ? 'wss:' : 'ws:'
  return new URL('/ws/host', base).href
}
