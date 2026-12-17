import type { A3Event } from './api3'
import type { EphemeralSseEvent } from './eventTypes'

export type StreamingDraft = {
  runId: string | null
  text: string
  reasoning: string
  startedAt: number
  reasoningStartedAt: number | null
}

export type StreamClearTrigger =
  | { kind: 'stream_reset'; reason: string | null }
  | { kind: 'durable'; event: A3Event }
  | { kind: 'manual' }

const MAX_DRAFT_CHARS = 64 * 1024

function closesDraft(event: A3Event): boolean {
  return (
    ['assistant_message', 'tool_call', 'error', 'question_requested', 'approval_requested'].includes(
      event.type,
    ) ||
    (event.type === 'run_state' &&
      typeof event.payload.status === 'string' &&
      event.payload.status.trim().length > 0 &&
      !['active', 'running', 'resumed', 'queued'].includes(event.payload.status))
  )
}

/** One buffer per subscription. Its only output is transient UI state. */
export function bufferStreamingDraft(
  threadId: string,
  render: (draft: StreamingDraft | null) => void,
  frames = {
    request: (callback: FrameRequestCallback) => requestAnimationFrame(callback),
    cancel: (handle: number) => cancelAnimationFrame(handle),
  },
  onBeforeClear?: (draft: StreamingDraft, trigger: StreamClearTrigger) => void,
) {
  let draft: StreamingDraft | null = null
  let frame: number | undefined

  const clear = (trigger: StreamClearTrigger = { kind: 'manual' }) => {
    if (draft && (draft.text || draft.reasoning)) {
      onBeforeClear?.(draft, trigger)
    }
    if (frame !== undefined) frames.cancel(frame)
    frame = undefined
    draft = null
    render(null)
  }

  return {
    clear: () => clear({ kind: 'manual' }),
    onDurable(event: A3Event) {
      if (event.thread_id !== threadId) return
      if (event.type === 'reasoning') {
        if (draft && draft.reasoning) {
          if (draft.text) {
            draft = { ...draft, reasoning: '', reasoningStartedAt: null }
            render(draft)
          } else {
            clear({ kind: 'durable', event })
          }
        }
        return
      }
      if (closesDraft(event)) {
        clear({ kind: 'durable', event })
      }
    },
    onEphemeral(type: EphemeralSseEvent, payload: Record<string, unknown>) {
      if (payload.thread_id !== threadId) return
      const runId = typeof payload.run_id === 'string' && payload.run_id ? payload.run_id : null
      if (type === 'stream_reset') {
        if (!runId || !draft || draft.runId === runId) {
          clear({
            kind: 'stream_reset',
            reason: typeof payload.reason === 'string' ? payload.reason : null,
          })
        }
        return
      }
      if (typeof payload.text !== 'string' || !payload.text) return
      const now = Date.now()
      const next: StreamingDraft =
        draft && draft.runId === runId
          ? draft
          : {
              runId,
              text: '',
              reasoning: '',
              startedAt: now,
              reasoningStartedAt: null,
            }
      const field = type === 'assistant_delta' ? 'text' : 'reasoning'
      const value = (next[field] + payload.text).slice(0, MAX_DRAFT_CHARS)
      if (value === next[field]) return
      draft = {
        ...next,
        [field]: value,
        reasoningStartedAt:
          field === 'reasoning' && next.reasoningStartedAt === null ? now : next.reasoningStartedAt,
      }
      frame ??= frames.request(() => {
        frame = undefined
        render(draft)
      })
    },
  }
}
