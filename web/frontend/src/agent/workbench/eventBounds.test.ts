import { expect, test } from 'vitest'
import type { A3Event } from './api3'
import { MAX_PENDING_DELIVERIES, MAX_THREAD_EVENTS, MAX_TRACKED_CURSORS, boundThreadEvents, mergeThreadEvents, setBoundedThreadEntry } from './eventBounds'

function event(seq: number, type = 'tool_progress', payload: A3Event['payload'] = {}, runId = 'new', threadId = 't'): A3Event {
  return { thread_id: threadId, seq, type, payload, run_id: runId, created_at: String(seq) }
}

test('retains pending interrupts and paired context when the event window fills', () => {
  const old = [
    event(1, 'user_message', {}, 'approval'),
    event(2, 'tool_call', { call_id: 'call' }, 'approval'),
    event(3, 'approval_requested', { approval_id: 'a', call_id: 'call' }, 'approval'),
    event(4, 'approval_requested', { approval_id: 'b' }, 'finished'),
    event(5, 'approval_decided', { approval_id: 'b' }, 'finished'),
    event(6, 'question_requested', { question_id: 'q1' }, 'question'),
    event(7, 'question_answered', { question_id: 'q1' }, 'question'),
    event(8, 'question_requested', { question_id: 'q2' }, 'question'),
  ]
  const fresh = Array.from({ length: 2500 }, (_, i) => event(i + 9))
  const retained = boundThreadEvents([...old, ...fresh])
  expect(retained).toHaveLength(MAX_THREAD_EVENTS)
  expect(retained.slice(0, 6).map(item => item.seq)).toEqual([1, 2, 3, 6, 7, 8])
  expect(retained.at(-1)?.seq).toBe(2508)
  const resolved = mergeThreadEvents('t', retained, [event(2509, 'run_state', { status: 'cancelled' }, 'approval')])
  expect(resolved.some(item => item.seq === 1)).toBe(false)
  expect(resolved.some(item => item.seq === 8)).toBe(true)
})

test('merges an early POST receipt with ordered SSE without duplicating or losing events', () => {
  expect(mergeThreadEvents('t', [event(1), event(3)], [event(2), event(3), event(4), event(5, 'error', {}, 'new', 'other')])
    .map(item => item.seq)).toEqual([1, 2, 3, 4])
})

test.each([MAX_TRACKED_CURSORS, MAX_PENDING_DELIVERIES])('protects the active entry when evicting a map at %i entries', (limit) => {
  const entries = new Map<string, number>([['active', 9]])
  for (let i = 0; i <= limit; i++) setBoundedThreadEntry(entries, String(i), i, limit, 'active')
  expect(entries.size).toBe(limit)
  expect(entries.get('active')).toBe(9)
  expect(entries.has('0')).toBe(false)
  expect(entries.get(String(limit))).toBe(limit)
})
