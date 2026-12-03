import type { A3Event } from './api3'
import type { EphemeralSseEvent } from './eventTypes'

export type StreamingDraft = { runId: string | null; text: string; reasoning: string }

const MAX_DRAFT_CHARS = 64 * 1024

function closesDraft(event: A3Event): boolean {
  return ['assistant_message', 'tool_call', 'error', 'question_requested', 'approval_requested'].includes(event.type) ||
    (event.type === 'run_state' && !['active', 'running', 'resumed', 'queued'].includes(String(event.payload.status)))
}

/** One buffer per subscription. Its only output is transient UI state. */
export function bufferStreamingDraft(
  threadId: string,
  render: (draft: StreamingDraft | null) => void,
  frames = {
    request: (callback: FrameRequestCallback) => requestAnimationFrame(callback),
    cancel: (handle: number) => cancelAnimationFrame(handle),
  },
) {
  let draft: StreamingDraft | null = null
  let frame: number | undefined

  const clear = () => {
    if (frame !== undefined) frames.cancel(frame)
    frame = undefined
    draft = null
    render(null)
  }

  return {
    clear,
    onDurable(event: A3Event) {
      if (event.thread_id === threadId && closesDraft(event)) clear()
    },
    onEphemeral(type: EphemeralSseEvent, payload: Record<string, unknown>) {
      if (payload.thread_id !== threadId) return
      const runId = typeof payload.run_id === 'string' && payload.run_id ? payload.run_id : null
      if (type === 'stream_reset') {
        if (!runId || draft?.runId === runId) clear()
        return
      }
      if (typeof payload.text !== 'string' || !payload.text) return
      const next = draft?.runId === runId ? draft : { runId, text: '', reasoning: '' }
      const field = type === 'assistant_delta' ? 'text' : 'reasoning'
      const value = (next[field] + payload.text).slice(0, MAX_DRAFT_CHARS)
      if (value === next[field]) return
      draft = { ...next, [field]: value }
      frame ??= frames.request(() => {
        frame = undefined
        render(draft)
      })
    },
  }
}
