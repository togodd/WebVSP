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

const STOP_RECONCILE_MS = 6000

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

  const clearStopReconcile = () => {
    if (stopReconcileTimer !== null) {
      window.clearTimeout(stopReconcileTimer)
      stopReconcileTimer = null
    }
  }

  const close = () => {
    clearStopReconcile()
    clearLedgerRefresh()
    if (activeEventSource) {
      activeEventSource.close()
      activeEventSource = null
    }
    if (activeDraftBuffer) {
      activeDraftBuffer.clear()
      activeDraftBuffer = null
    }
    activeStreamThreadId = null
  }

  const open = (threadId: string, afterSeq: number) => {
    close()
    activeStreamThreadId = threadId
    const draftBuffer = bufferStreamingDraft(
      threadId,
      (streaming) => {
        if (activeStreamThreadId === threadId) cb.onStreamingChange(streaming)
      },
      undefined,
      (draft, trigger) => {
        if (activeStreamThreadId === threadId) cb.onBeforeDraftClear(draft, trigger)
      },
    )
    activeDraftBuffer = draftBuffer

    const url = agent3.streamUrl(threadId, afterSeq)
    const es = new EventSource(url)
    activeEventSource = es
    let openedOnce = false

    es.onopen = () => {
      if (activeEventSource !== es) return
      cb.onConnectedChange(true)
      if (openedOnce && cb.isRunActive()) {
        void agent3
          .thread(threadId)
          .then((res) => {
            if (cb.getActiveThreadId() !== threadId) return
            const after = cb.getLastSeq()
            const fresh = res.events.filter((e) => e.seq > after)
            if (fresh.length) cb.onDurableEvents(fresh)
            const status = String(res.thread?.status ?? '')
            if (!ACTIVE_RUN_STATUSES.has(status)) {
              clearStopReconcile()
              cb.onTerminalReconcile()
            }
          })
          .catch(() => {})
      }
      openedOnce = true
    }
    es.onerror = () => {
      if (activeEventSource === es) cb.onConnectedChange(false)
    }

    for (const type of AGENT_EVENT_TYPES) {
      es.addEventListener(type, (raw) => {
        try {
          const ev = JSON.parse((raw as MessageEvent).data) as A3Event
          if (ev.thread_id !== threadId) return
          draftBuffer.onDurable(ev)
          cb.onDurableEvents([ev])
        } catch {
          /* ignore malformed frame */
        }
      })
    }

    for (const type of EPHEMERAL_SSE_EVENTS) {
      es.addEventListener(type, (raw) => {
        try {
          const payload = JSON.parse((raw as MessageEvent).data) as Record<string, unknown>
          draftBuffer.onEphemeral(type as EphemeralSseEvent, payload)
        } catch {
          /* ignore */
        }
      })
    }
  }

  const scheduleStopReconcile = (threadId: string) => {
    clearStopReconcile()
    stopReconcileTimer = window.setTimeout(() => {
      stopReconcileTimer = null
      if (cb.getActiveThreadId() !== threadId) return
      if (!cb.isStopping() && !cb.isRunActive()) return
      void agent3
        .thread(threadId)
        .then((res) => {
          if (cb.getActiveThreadId() !== threadId) return
          const after = cb.getLastSeq()
          const fresh = res.events.filter((e) => e.seq > after)
          if (fresh.length) cb.onDurableEvents(fresh)
          const status = String(res.thread?.status ?? '')
          if (!ACTIVE_RUN_STATUSES.has(status)) {
            cb.onTerminalReconcile()
          }
        })
        .catch(() => {
          if (cb.getActiveThreadId() === threadId) cb.onStopReconcileError()
        })
    }, STOP_RECONCILE_MS)
  }

  return { open, close, clearStopReconcile, scheduleStopReconcile }
}
