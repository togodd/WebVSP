/** SSE subscription and durable event reducer for an active Agent thread. */
import type { Dispatch, MutableRefObject, SetStateAction } from 'react'
import { AgentHttpError } from '../httpClient'
import { saveConnection, storedConnection } from '../connectionStorage'
import { useAgent } from '../store'
import { useWorkspaceFiles } from '../../workspace/store'
import {
  agent3,
  type A3Event,
  type A3QuestionAnswer,
  type A3Task,
  type A3Thread,
} from './api3'
import { AGENT_EVENT_TYPES, EPHEMERAL_SSE_EVENTS, type EphemeralSseEvent } from './eventTypes'
import { MAX_TRACKED_CURSORS, setBoundedThreadEntry } from './eventBounds'
import { workspaceMutationPaths } from './delivery'
import { THREAD_KEY } from './presentation'
import { bufferStreamingDraft, type StreamingDraft } from './streaming'
import { modelStepTokens } from './trace'

export interface ThreadStreamBindings {
  threadId: string
  generation: number
  activeThreadId: MutableRefObject<string | null>
  threadGeneration: MutableRefObject<number>
  cursors: MutableRefObject<Map<string, number>>
  cursorFor: (threadId: string) => number
  merge: (threadId: string, fresh: A3Event[]) => void
  confirmDelivery: (event: A3Event) => void
  refreshMemory: () => Promise<void> | void
  refreshLedger: () => Promise<void> | void
  onLiveModelApplied?: () => void
  setStreamingDraft: Dispatch<SetStateAction<StreamingDraft | null>>
  setTotalTokens: Dispatch<SetStateAction<number>>
  setRunActive: Dispatch<SetStateAction<boolean>>
  setThread: Dispatch<SetStateAction<A3Thread | null>>
  setEvents: Dispatch<SetStateAction<A3Event[]>>
  setTask: Dispatch<SetStateAction<A3Task | null>>
  setAnsweredQuestions: Dispatch<SetStateAction<Record<string, A3QuestionAnswer>>>
  setConnectionRevision: Dispatch<SetStateAction<number>>
}

const VALID_RUN_STATUSES = new Set([
  'running', 'active', 'waiting_approval', 'waiting_question', 'waiting_browser',
  'idle', 'failed', 'paused', 'stopped', 'completed', 'blocked',
])

export function subscribeThreadStream(b: ThreadStreamBindings): () => void {
  const { threadId, generation } = b
  let closed = false
  const active = () =>
    !closed && b.activeThreadId.current === threadId && b.threadGeneration.current === generation
  let source: EventSource | undefined
  let retry: number | undefined
  const liveDraft = bufferStreamingDraft(threadId, b.setStreamingDraft)

  const ephemeralHandler = (raw: MessageEvent) => {
    if (!active()) return
    try {
      liveDraft.onEphemeral(raw.type as EphemeralSseEvent, JSON.parse(raw.data))
    } catch {
      /* ignore malformed */
    }
  }

  const handler = (raw: MessageEvent) => {
    try {
      const event = JSON.parse(raw.data) as A3Event
      if (
        !active() ||
        event.thread_id !== threadId ||
        !Number.isSafeInteger(event.seq) ||
        event.seq <= b.cursorFor(threadId)
      )
        return
      setBoundedThreadEntry(b.cursors.current, threadId, event.seq, MAX_TRACKED_CURSORS, threadId)
      liveDraft.onDurable(event)
      if (event.type === 'tool_result') {
        const paths = workspaceMutationPaths(event.payload)
        if (paths) void useWorkspaceFiles.getState().refreshFromAgent(paths)
        const tool = String(event.payload.tool ?? '')
        if (tool === 'design_ledger' || tool.startsWith('ledger_')) void b.refreshLedger()
        if (tool === 'design_candidate_apply' || tool === 'model_open') b.onLiveModelApplied?.()
      }
      if (event.type === 'user_message') b.confirmDelivery(event)
      if (event.type === 'model_step') b.setTotalTokens(total => total + modelStepTokens(event.payload))
      if (event.type === 'memory_proposed') void b.refreshMemory()
      if (event.type === 'error') b.setRunActive(false)
      else if (event.type === 'task_progress') {
        const nextTask = (event.payload as { task?: A3Task }).task
        if (nextTask && nextTask.thread_id === threadId) b.setTask(nextTask)
      } else if (event.type === 'question_requested') {
        b.setRunActive(false)
        b.setThread(cur => cur?.id === threadId ? { ...cur, status: 'waiting_question', last_seq: event.seq } : cur)
      } else if (event.type === 'question_answered') {
        const payload = event.payload as { question_id?: string; answer?: A3QuestionAnswer }
        if (payload.question_id && payload.answer) {
          b.setAnsweredQuestions(cur => ({ ...cur, [payload.question_id!]: payload.answer! }))
        }
      } else if (event.type === 'task_suspended') {
        b.setRunActive(false)
        const nextStatus = String(event.payload.status ?? 'paused')
        b.setThread(cur => cur?.id === threadId ? { ...cur, status: nextStatus, last_seq: event.seq } : cur)
        b.setTask(cur => cur ? { ...cur, status: nextStatus } : cur)
      } else if (event.type === 'run_state') {
        const status = String(event.payload.status ?? '')
        const nextStatus =
          status === 'queued' || status === 'resumed' ? 'running'
            : status === 'cancelled' ? 'paused' : status
        if (VALID_RUN_STATUSES.has(nextStatus)) {
          b.setRunActive(nextStatus === 'running' || nextStatus === 'active')
          b.setThread(cur => cur?.id === threadId ? { ...cur, status: nextStatus, last_seq: event.seq } : cur)
          b.setTask(cur => {
            if (!cur) return cur
            if (nextStatus === 'running' && ['completed', 'stopped', 'blocked'].includes(cur.status)) return null
            if (nextStatus === 'idle' && ['completed', 'stopped', 'blocked'].includes(cur.status)) {
              return { ...cur, status: cur.status }
            }
            return { ...cur, status: nextStatus }
          })
        }
      }
      b.merge(threadId, [event])
    } catch {
      /* ignore malformed */
    }
  }

  const subscribe = () => {
    if (!active()) return
    const stream = new EventSource(agent3.streamUrl(threadId, b.cursorFor(threadId)))
    source = stream
    AGENT_EVENT_TYPES.forEach(type => stream.addEventListener(type, handler as EventListener))
    EPHEMERAL_SSE_EVENTS.forEach(type => stream.addEventListener(type, ephemeralHandler as EventListener))
    stream.onerror = () => {
      if (stream.readyState === EventSource.OPEN || !active()) return
      stream.close()
      liveDraft.clear()
      window.clearTimeout(retry)
      void agent3.thread(threadId).then(loaded => {
        if (!active()) return
        b.merge(threadId, loaded.events)
        b.setThread(cur => cur?.id === threadId && cur.last_seq <= loaded.thread.last_seq ? loaded.thread : cur)
        if (b.cursorFor(threadId) <= loaded.thread.last_seq) {
          b.setRunActive(['running', 'active', 'queued'].includes(loaded.thread.status))
          const latestTask = loaded.events.findLast(ev => ev.type === 'task_progress')?.payload.task as A3Task | undefined
          if (latestTask?.thread_id === threadId) {
            b.setTask(cur => cur?.id === latestTask.id && (cur.version ?? 0) > (latestTask.version ?? 0) ? cur : latestTask)
          }
        }
      }).catch(async caught => {
        if (!active() || !(caught instanceof AgentHttpError) || caught.status !== 404) return
        if (storedConnection(THREAD_KEY) === threadId) saveConnection(THREAD_KEY, null)
        await useAgent.getState().refresh()
        if (!active()) return
        b.activeThreadId.current = null
        b.setThread(null)
        b.setEvents([])
        b.setTask(null)
        b.setRunActive(false)
        b.setConnectionRevision(cur => cur + 1)
      }).finally(() => {
        if (active()) retry = window.setTimeout(subscribe, 1500)
      })
    }
  }

  subscribe()
  return () => {
    closed = true
    liveDraft.clear()
    source?.close()
    window.clearTimeout(retry)
  }
}
