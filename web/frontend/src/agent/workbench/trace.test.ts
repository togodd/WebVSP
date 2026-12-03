import { describe, expect, it } from 'vitest'
import type { A3Event } from './api3'
import { filterTrace, mergeTrace } from './trace'

const event = (seq: number, type: string, payload: A3Event['payload'] = {}, thread_id = 't'): A3Event => ({
  seq, type, payload, thread_id, run_id: 'r', created_at: new Date(seq * 100).toISOString(),
})

describe('Trace waterfall', () => {
  it('pairs old call and result, using timestamps in the absence of timing', () => {
    const trace = mergeTrace('t', undefined, [
      event(1, 'user_message', { text: 'Read geometry' }),
      event(2, 'tool_call', { tool: 'vsp_analyze', call_id: 'x', args: { method: 'VLM' } }),
      event(5, 'tool_result', { tool: 'vsp_analyze', call_id: 'x', ok: true, data: [1] }),
    ])
    expect(trace.summary.step_count).toBe(1)
    expect(trace.turns[0].steps[0]).toMatchObject({ id: 't:2', kind: 'solver', duration_ms: 300,
      input: { method: 'VLM' }, output: [1] })
  })

  it('joins a live result to its persisted step and counts each model invocation once', () => {
    const old = [event(1, 'user_message'), event(2, 'tool_call', { tool: 'geometry_inspect', call_id: 'x' })]
    const model = event(4, 'model_step', { prompt_tokens: 100, completion_tokens: 20, cached_tokens: 45 })
    const saved = mergeTrace('t', undefined, old)
    const trace = mergeTrace('t', saved, [
      old[1], event(3, 'tool_result', { tool: 'geometry_inspect', call_id: 'x', duration_ms: 10 }),
      model, model, event(5, 'model_step', {}, 'other'),
    ])
    expect(trace.summary).toMatchObject({ step_count: 2, prompt_tokens: 100, completion_tokens: 20, cache_hit_rate: 0.45 })
    expect(trace.turns[0].steps[0]).toMatchObject({ status: 'ok', duration_ms: 10 })
    expect(saved.turns[0].steps[0].status).toBe('running')
  })

  it('filters latest turns and only keeps matching steps', () => {
    const trace = mergeTrace('t', undefined, [
      event(1, 'user_message'), event(2, 'model_step'),
      event(3, 'user_message'), event(4, 'approval_requested'), event(5, 'error'),
    ])
    expect(filterTrace(trace, 'llm', true)).toEqual([])
    expect(filterTrace(trace, 'guard', true)[0].steps.map(step => step.kind)).toEqual(['guard'])
    expect(filterTrace(trace, 'all', false)).toHaveLength(2)
  })
})
