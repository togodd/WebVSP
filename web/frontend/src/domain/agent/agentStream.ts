/**
 * SSE Stream Controller for Agent threads:
 * Manages EventSource lifecycle, streaming draft buffering, reconnect reconciliation,
 * and anti-zombie stop timers outside the core Zustand store.
 */
import { agent3, type A3Event } from '../../agent/workbench/api3'
import {
  AGENT_EVENT_TYPES,
  EPHEMERAL_SSE_EVENTS,
  type EphemeralSseEvent,
} from '../../agent/workbench/eventTypes'
import {
  bufferStreamingDraft,
  type StreamClearTrigger,
  type StreamingDraft,
} from '../../agent/workbench/streaming'
import { clearLedgerRefresh } from './agentSideEffects'
import { ACTIVE_RUN_STATUSES } from './eventDerivation'

const STOP_RECONCILE_MS = 4000
const STOP_RECONCILE_MAX_ATTEMPTS = 5
const SSE_RECONNECT_BASE_MS = 1000
const SSE_RECONNECT_MAX_MS = 15000

export interface StreamCallbacks {
  getActiveThreadId: () => string | null
  getLastSeq: () => number
  isRunActive: () => boolean
  isStopping: () => boolean
  onConnectedChange: (connected: boolean) => void
  onStreamingChange: (streaming: StreamingDraft | null) => void
  onBeforeDraftClear: (draft: StreamingDraft, trigger: StreamClearTrigger) => void
  onDurableEvents: (events: A3Event[]) => void
  onTerminalReconcile: () => void
  onStopReconcileError: () => void
}

export function createAgentStreamController(cb: StreamCallbacks) {
  let activeEventSource: EventSource | null = null
  let activeDraftBuffer: ReturnType<typeof bufferStreamingDraft> | null = null
  let activeStreamThreadId: string | null = null
  let stopReconcileTimer: number | null = null
  let reconnectTimer: number | null = null
  let reconnectAttempt = 0
  let streamGen = 0
  let stopReconcileGen = 0

  const clearStopReconcile = () => {
    stopReconcileGen += 1
    if (stopReconcileTimer !== null) {
      window.clearTimeout(stopReconcileTimer)
      stopReconcileTimer = null
    }
  }

  const clearReconnect = () => {
    if (reconnectTimer !== null) {
      window.clearTimeout(reconnectTimer)
      reconnectTimer = null
    }
  }

  const close = () => {
    streamGen += 1
    clearStopReconcile()
    clearReconnect()
    clearLedgerRefresh()
    reconnectAttempt = 0
    if (activeEventSource) {
      activeEventSource.close()
      activeEventSource = null
    }
    if (activeDraftBuffer) {
      activeDraftBuffer.clear()
      activeDraftBuffer = null
    }
    activeStreamThreadId = null
    cb.onConnectedChange(false)
  }

  const reconcileThread = (threadId: string, gen: number) => {
    const seqAtStart = cb.getLastSeq()
    return agent3.thread(threadId).then((res) => {
      if (gen !== streamGen || cb.getActiveThreadId() !== threadId) return
      const after = cb.getLastSeq()
      const fresh = res.events.filter((e) => e.seq > after)
      if (fresh.length) {
        for (const ev of fresh) activeDraftBuffer?.onDurable(ev)
        cb.onDurableEvents(fresh)
      }
      const maxRespSeq = res.events.length ? res.events[res.events.length - 1].seq : 0
      // Only treat the HTTP snapshot as authoritative terminal state if no newer local event arrived mid-flight.
      const status = String(res.thread?.status ?? '')
      if (!ACTIVE_RUN_STATUSES.has(status) && cb.getLastSeq() <= Math.max(seqAtStart, maxRespSeq)) {
        activeDraftBuffer?.clear()
        clearStopReconcile()
        cb.onTerminalReconcile()
      }
    })
  }

  const connectEventSource = (
    threadId: string,
    afterSeq: number,
    gen: number,
    reconnecting: boolean,
  ) => {
    if (gen !== streamGen || activeStreamThreadId !== threadId) return
    if (activeEventSource) {
      activeEventSource.close()
      activeEventSource = null
    }
    const cursor = Math.max(afterSeq, cb.getLastSeq())
    const url = agent3.streamUrl(threadId, cursor)
    const es = new EventSource(url)
    activeEventSource = es

    es.onopen = () => {
      if (gen !== streamGen || activeEventSource !== es) return
      reconnectAttempt = 0
      cb.onConnectedChange(true)
      if (reconnecting && (cb.isRunActive() || cb.isStopping())) {
        void reconcileThread(threadId, gen).catch(() => {})
      }
    }
    es.onerror = () => {
      if (gen !== streamGen || activeEventSource !== es) return
      cb.onConnectedChange(false)
      // Always close and reopen with the latest seq cursor (avoids browser EventSource
      // looping on the initial `?after=0` URL or staying dead in EventSource.CLOSED).
      es.close()
      activeEventSource = null
      clearReconnect()
      const delay = Math.min(SSE_RECONNECT_MAX_MS, SSE_RECONNECT_BASE_MS * 2 ** Math.min(reconnectAttempt, 4))
      reconnectAttempt += 1
      reconnectTimer = window.setTimeout(() => {
        reconnectTimer = null
        connectEventSource(threadId, cb.getLastSeq(), gen, true)
      }, delay)
    }

    const draftBuffer = activeDraftBuffer
    for (const type of AGENT_EVENT_TYPES) {
      es.addEventListener(type, (raw) => {
        if (gen !== streamGen || activeEventSource !== es) return
        try {
          const ev = JSON.parse((raw as MessageEvent).data) as A3Event
          if (ev.thread_id !== threadId) return
          draftBuffer?.onDurable(ev)
          cb.onDurableEvents([ev])
        } catch {
          /* ignore malformed frame */
        }
      })
    }

    for (const type of EPHEMERAL_SSE_EVENTS) {
      es.addEventListener(type, (raw) => {
        if (gen !== streamGen || activeEventSource !== es) return
        try {
          const payload = JSON.parse((raw as MessageEvent).data) as Record<string, unknown>
          draftBuffer?.onEphemeral(type as EphemeralSseEvent, payload)
        } catch {
          /* ignore */
        }
      })
    }
  }

  const open = (threadId: string, afterSeq: number, reconnecting = false) => {
    close()
    const gen = streamGen
    activeStreamThreadId = threadId
    activeDraftBuffer = bufferStreamingDraft(
      threadId,
      (streaming) => {
        if (activeStreamThreadId === threadId) cb.onStreamingChange(streaming)
      },
      undefined,
      (draft, trigger) => {
        if (activeStreamThreadId === threadId) cb.onBeforeDraftClear(draft, trigger)
      },
    )
    connectEventSource(threadId, afterSeq, gen, reconnecting)
  }

  const scheduleStopReconcile = (threadId: string, attempt = 0) => {
    clearStopReconcile()
    const stopGen = stopReconcileGen
    const gen = streamGen
    stopReconcileTimer = window.setTimeout(() => {
      stopReconcileTimer = null
      if (stopGen !== stopReconcileGen || gen !== streamGen || cb.getActiveThreadId() !== threadId) return
      if (!cb.isStopping() && !cb.isRunActive()) return
      void agent3
        .thread(threadId)
        .then((res) => {
          if (stopGen !== stopReconcileGen || gen !== streamGen || cb.getActiveThreadId() !== threadId) return
          const after = cb.getLastSeq()
          const fresh = res.events.filter((e) => e.seq > after)
          if (fresh.length) {
            for (const ev of fresh) activeDraftBuffer?.onDurable(ev)
            cb.onDurableEvents(fresh)
          }
          const status = String(res.thread?.status ?? '')
          if (!ACTIVE_RUN_STATUSES.has(status)) {
            activeDraftBuffer?.clear()
            cb.onTerminalReconcile()
          } else if (attempt + 1 < STOP_RECONCILE_MAX_ATTEMPTS && cb.isStopping()) {
            scheduleStopReconcile(threadId, attempt + 1)
          } else {
            cb.onStopReconcileError()
          }
        })
        .catch(() => {
          if (stopGen === stopReconcileGen && gen === streamGen && cb.getActiveThreadId() === threadId) {
            cb.onStopReconcileError()
          }
        })
    }, STOP_RECONCILE_MS)
  }

  return { open, close, clearStopReconcile, scheduleStopReconcile }
}
