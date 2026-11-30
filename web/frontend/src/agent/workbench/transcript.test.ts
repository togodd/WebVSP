import { describe, expect, it } from 'vitest'
import type { A3Event } from './api3'
import { buildTranscript } from './transcript'

function event(seq: number, type: string, payload: A3Event['payload'] = {}, run_id = 'run'): A3Event {
  return { seq, type, payload, run_id, thread_id: 'thread', created_at: '' }
}

const call = (seq: number, call_id: string, tool = 'model.inspect') => event(seq, 'tool_call', { call_id, tool })
const result = (seq: number, call_id?: string, tool = 'model.inspect') => event(seq, 'tool_result', { call_id, tool, ok: true })

function replyParts(events: A3Event[]) {
  const reply = buildTranscript(events).at(-1)
  if (reply?.kind !== 'reply') throw new Error('Expected an Agent reply')
  return reply.parts.map(part => part.kind === 'tool' ? [part.call?.seq, part.result?.seq] : part.event.seq)
}

describe('Agent transcript', () => {
  it('binds progress to the exact call and retains it across durable replay', () => {
    const events = [call(1,'a'),call(2,'b'),event(3,'tool_progress',{call_id:'a',stage:'solver'}),event(4,'tool_progress',{call_id:'b',stage:'model'})]
    const reply = buildTranscript(events)[0]
    if (reply.kind !== 'reply') throw Error('Missing reply')
    expect(reply.parts).toHaveLength(2)
    expect(reply.parts[0]).toMatchObject({kind:'tool',progress:{seq:3}})
    expect(reply.parts[1]).toMatchObject({kind:'tool',progress:{seq:4}})
  })
  it('updates each call in place and preserves intervening reply text even when tools finish out of order', () => {
    const events = [event(1, 'user_message'), call(2, 'a'), event(3, 'assistant_message'), call(4, 'b')]
    const queued = buildTranscript(events)[1]
    const finished = [...events, result(5, 'b'), result(6, 'a'), event(7, 'assistant_message')]
    expect(buildTranscript(finished)[1].key).toBe(queued.key)
    expect(replyParts(events)).toEqual([[2, undefined], 3, [4, undefined]])
    expect(replyParts(finished)).toEqual([[2, 6], 3, [4, 5], 7])
  })

  it('pairs ID-less history only when the name identifies one pending call in the run', () => {
    expect(replyParts([call(1, 'a'), result(2)])).toEqual([[1, 2]])
    expect(replyParts([call(1, 'a'), call(2, 'b'), result(3)])).toEqual([[1, undefined], [2, undefined], [undefined, 3]])
    expect(replyParts([call(1, 'a'), result(2, 'other')])).toEqual([[1, undefined], [undefined, 2]])
  })

  it('pairs a result with the original call when approval replays the same call ID', () => {
    const events = [call(1, 'a'), event(2, 'approval_requested'), event(3, 'approval_decided'), call(4, 'a'), result(5, 'a')]
    expect(replyParts(events)).toEqual([[1, 5], 2, 3])
  })

  it('reserves exact matches and retains requests whose result is missing', () => {
    expect(replyParts([call(1, 'a'), result(2), result(3, 'a')])).toEqual([[1, 3], [undefined, 2]])
  })

  it('keeps task progress out of prose while retaining inline questions', () => {
    const events = [event(1, 'user_message'), event(2, 'task_progress', { task: { id: 't', thread_id: 'thread' } }),
      event(3, 'question_requested', { question_id: 'q', question: 'Pick one', options: [] })]
    const transcript = buildTranscript(events)
    expect(transcript).toHaveLength(2)
    expect(transcript[1]).toMatchObject({ kind: 'reply', parts: [{ event: { type: 'question_requested' } }] })
  })

  it('shows one visible surface for the runtime verification caveat', () => {
    const warning = event(3, 'verification_warning', { warnings: ['claim unverified'] })
    const runtime = event(4, 'assistant_message', { content: 'Runtime verification: claim unverified',
      source: 'runtime', reason: 'final_answer_claim_unverified' })
    expect(replyParts([event(1, 'user_message'), event(2, 'assistant_message', { content: 'answer' }), warning, runtime]))
      .toEqual([2, 3])
    expect(replyParts([event(1, 'user_message'), event(2, 'assistant_message', { content: 'answer' }),
      event(4, 'assistant_message', { content: 'Runtime verification: older', source: 'runtime' })]))
      .toEqual([2, 4])
  })

  it('keeps cancellation, approvals and errors in order without pairing across runs', () => {
    const events = [call(1, 'a'), event(2, 'approval_requested'), event(3, 'run_state', { status: 'cancelled' }),
      { ...result(4, 'a'), run_id: 'resumed' }, event(5, 'error', { message: 'Failed' }, 'resumed')]
    const transcript = buildTranscript(events)
    expect(transcript).toHaveLength(2)
    expect(transcript[0]).toMatchObject({ ended: true, parts: [{ kind: 'tool', call: { seq: 1 }, result: undefined },
      { event: { seq: 2 } }, { event: { seq: 3 } }] })
    expect(replyParts(events)).toEqual([[undefined, 4], 5])
    expect(transcript[1]).toMatchObject({ ended: true })
  })
})
