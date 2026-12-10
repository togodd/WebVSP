/**
 * The page side of the host bridge: run scoped API calls the agent asks for.
 *
 * The page owns the engine and isolated Workers. This module connects to the
 * agent backend over a WebSocket and dispatches scoped workspace, inspection,
 * and isolated design operations.
 */
import { getEngineSessionId } from '../api/wasmEngine'
import { runEngineeringRead } from './engineeringBridge'
import { GEOMETRY_INSPECT_V1_ROUTE } from './geometryInspect'
import { runAgentDesign } from './designBridge'
import { runAgentWorkspace, type BrowserRunTarget } from './workspaceBridge'
import { useAgent } from './store'
import { agentBase } from './httpClient'
import { BridgeScheduler, bridgeLane } from './bridgeScheduler'

export interface BridgeOptions {
  url?: string
}

let reconnectActiveBridge: (() => void) | undefined
export function reconnectAgentBridge(): void {
  reconnectActiveBridge?.()
}

/** Connect the page to the agent backend and serve its API calls until disposed. */
export function startAgentBridge(options: BridgeOptions = {}): () => void {
  const url = options.url ?? defaultSocketUrl()
  let closed = false
  let socket: WebSocket | null = null
  let retry: ReturnType<typeof setTimeout> | undefined
  let heartbeat: ReturnType<typeof setInterval> | undefined

  const HEARTBEAT_INTERVAL_MS = 15_000
  const HEARTBEAT_TIMEOUT_MS = 10_000

  const clearHeartbeat = () => {
    if (heartbeat !== undefined) {
      clearInterval(heartbeat)
      heartbeat = undefined
    }
  }

  const scheduler = new BridgeScheduler()
  const controllers = new Set<AbortController>()

  const open = () => {
    if (closed) return
    clearHeartbeat()
    const connection = new WebSocket(url)
    socket = connection
    let awaitingPongSince: number | null = null
    // Live writes cannot be rolled back by cancelling their transport. Isolated
    // operations can be terminated because they never own the page model.
    const queued = new Map<string, { cancelled: boolean; controller: AbortController; isolated: boolean }>()

    const dropConnection = (scheduleRetry: boolean) => {
      for (const request of queued.values()) if (request.isolated) request.controller.abort()
      if (socket === connection) {
        socket = null
        clearHeartbeat()
        useAgent.getState().setBridgeConnected(false)
        if (scheduleRetry && !closed && retry === undefined) {
          retry = setTimeout(() => {
            retry = undefined
            open()
          }, 2000)
        }
      }
      try { connection.close() } catch { /* ignore */ }
    }

    connection.onopen = () => {
      if (closed || socket !== connection) {
        try { connection.close() } catch { /* ignore */ }
        return
      }
      useAgent.getState().setBridgeConnected(true)
      connection.send(JSON.stringify({ type: 'hello', session_id: getEngineSessionId(), runtime: { engine: 'webvsp' } }))
      heartbeat = setInterval(() => {
        if (closed || socket !== connection || connection.readyState !== WebSocket.OPEN) {
          clearHeartbeat()
          return
        }
        const now = performance.now()
        if (awaitingPongSince !== null && now - awaitingPongSince >= HEARTBEAT_TIMEOUT_MS) {
          // Detach and schedule reconnect immediately rather than waiting 30-60s for a half-open TCP close handshake.
          dropConnection(true)
          return
        }
        if (awaitingPongSince === null) {
          awaitingPongSince = now
          try {
            connection.send(JSON.stringify({ type: 'ping', ts: Date.now() }))
          } catch {
            dropConnection(true)
          }
        }
      }, HEARTBEAT_INTERVAL_MS)
    }
    const cancelledReceipt = {
      ok: false, code: 'CANCELLED', effect_state: 'no_change', message: 'The browser call was cancelled.',
    }
    connection.onmessage = async (event) => {
      if (closed || socket !== connection) return
      const receivedAt = performance.now()
      let message: {
        type?: string
        id?: string
        api?: string
        timeout_ms?: number
        expires_at_ms?: number
        measure_bridge?: boolean
        args?: Record<string, unknown>
      }
      try {
        message = JSON.parse(String(event.data))
      } catch {
        return
      }
      if (!message || typeof message !== 'object' || Array.isArray(message)) return
      // Any valid server frame proves the socket is alive.
      awaitingPongSince = null
      if (message.type === 'pong' || message.type === 'welcome') return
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
      const { api, id, timeout_ms, expires_at_ms } = message
      // Prefer relative timeout_ms to stay immune to browser/server wall-clock skew.
      const deadline = typeof timeout_ms === 'number' && Number.isFinite(timeout_ms) && timeout_ms > 0
        ? performance.now() + timeout_ms
        : typeof expires_at_ms === 'number' && Number.isSafeInteger(expires_at_ms)
          ? performance.now() + (expires_at_ms - Date.now())
          : undefined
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
          if (!scoped) throw new Error(`Unsupported legacy bridge API: ${api}`)
          const target = __target as BrowserRunTarget | undefined
          if (!target || target.session_id !== getEngineSessionId() || target.project_id !== useAgent.getState().projectId || !/^run_[a-f0-9]{16}$/.test(target.run_id)) {
            return { ok: false, code: 'WORKSPACE_MISMATCH', message: 'Run is not bound to this browser project.' }
          }
          if (api.startsWith('engineering_design_')) return runAgentDesign(api, target, args, request.controller.signal, progress => {
            if (!request.cancelled && socket === connection && connection.readyState === WebSocket.OPEN)
              connection.send(JSON.stringify({ type: 'progress', id, progress }))
          })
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
      if (closed || socket !== connection) return
      clearHeartbeat()
      socket = null
      useAgent.getState().setBridgeConnected(false)
      if (!closed && retry === undefined) {
        retry = setTimeout(() => {
          retry = undefined
          open()
        }, 2000)
      }
    }
    connection.onerror = () => dropConnection(true)
  }

  const reconnect = () => {
    if (closed) return
    clearTimeout(retry)
    retry = undefined
    if (socket !== null) {
      const stale = socket
      socket = null
      clearHeartbeat()
      useAgent.getState().setBridgeConnected(false)
      try { stale.close() } catch { /* ignore */ }
    }
    open()
  }
  reconnectActiveBridge = reconnect
  open()
  return () => {
    closed = true
    clearHeartbeat()
    if (reconnectActiveBridge === reconnect) reconnectActiveBridge = undefined
    if (retry) clearTimeout(retry)
    retry = undefined
    for (const controller of controllers) controller.abort()
    const stale = socket
    socket = null
    try { stale?.close() } catch { /* ignore */ }
    useAgent.getState().setBridgeConnected(false)
  }
}

function defaultSocketUrl(): string {
  const base = new URL(agentBase(), window.location.href)
  base.protocol = base.protocol === 'https:' ? 'wss:' : 'ws:'
  return new URL('/ws/host', base).href
}
