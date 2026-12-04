import { describe, expect, it } from 'vitest'
import { mergeThreadEvents } from './eventBounds'
import { bufferStreamingDraft, type StreamingDraft } from './streaming'
import type { A3Event } from './api3'

const ids = { thread_id: 'thread-1', run_id: 'run-1' }

function harness() {
  let draft: StreamingDraft | null = null
  let nextFrame = 0
  const callbacks = new Map<number, FrameRequestCallback>()
  const frames = {
    request(callback: FrameRequestCallback) {
      callbacks.set(++nextFrame, callback)
      return nextFrame
    },
    cancel(handle: number) { callbacks.delete(handle) },
  }
  const stream = bufferStreamingDraft(ids.thread_id, (next) => { draft = next }, frames)
  const paint = () => {
    const pending = [...callbacks.values()]
    callbacks.clear()
    pending.forEach(callback => callback(0))
  }
  return { stream, callbacks, paint, draft: () => draft }
}

describe('Transient agent stream', () => {
  it('batches text and reasoning in one frame, isolated by thread and run', () => {
    const { stream, callbacks, paint, draft } = harness()
    stream.onEphemeral('assistant_delta', { ...ids, text: 'Wing' })
    stream.onEphemeral('assistant_delta', { ...ids, text: ' sized' })
    stream.onEphemeral('reasoning_delta', { ...ids, text: 'Check units' })
    stream.onEphemeral('assistant_delta', { ...ids, thread_id: 'other', text: 'ignored' })
    stream.onEphemeral('stream_reset', { ...ids, run_id: 'earlier-run' })
    expect(callbacks.size).toBe(1)
    expect(draft()).toBeNull()
    paint()
    expect(draft()).toEqual({ runId: 'run-1', text: 'Wing sized', reasoning: 'Check units' })
  })

  it('clears rendered and queued fragments when the draft is reset', () => {
    const { stream, paint, draft } = harness()
    stream.onEphemeral('assistant_delta', { ...ids, text: 'Original' })
    paint()
    stream.onEphemeral('reasoning_delta', { ...ids, text: 'Queued' })
    stream.onEphemeral('stream_reset', { ...ids, reason: 'malformed_tool_call' })
    paint()
    expect(draft()).toBeNull()
    stream.onEphemeral('assistant_delta', { ...ids, text: 'Corrected' })
    paint()
    expect(draft()).toEqual({ runId: 'run-1', text: 'Corrected', reasoning: '' })
  })

  it('keeps sequence and transcript durable, and cancels a pending paint on the final reply', () => {
    const { stream, paint, draft } = harness()
    const initial: A3Event = { ...ids, seq: 8, type: 'user_message', created_at: '', payload: { text: 'Size wing' } }
    const final: A3Event = { ...ids, seq: 9, type: 'assistant_message', created_at: '', payload: { content: 'Wing sized' } }
    const events = [initial]
    stream.onEphemeral('assistant_delta', { ...ids, seq: 999, text: 'Wing' })
    paint()
    expect(events.at(-1)?.seq).toBe(8)
    stream.onEphemeral('assistant_delta', { ...ids, text: ' sized' })
    stream.onDurable(final)
    paint()
    expect(draft()).toBeNull()
    expect(mergeThreadEvents(ids.thread_id, events, [final, final])).toEqual([initial, final])
  })

  it.each([
    ['tool_call', ''], ['error', ''], ['question_requested', ''],
    ['approval_requested', ''], ['run_state', 'waiting_browser'], ['run_state', 'idle'],
  ])('clears on %s %s', (type, status) => {
    const { stream, paint, draft } = harness()
    stream.onEphemeral('assistant_delta', { ...ids, text: 'In progress' })
    stream.onDurable({ ...ids, seq: 9, created_at: '', type, payload: { status } })
    paint()
    expect(draft()).toBeNull()
  })
})
