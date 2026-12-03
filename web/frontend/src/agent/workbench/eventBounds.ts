import type { A3Event } from './api3'

export const MAX_THREAD_EVENTS = 2000
export const MAX_TRACKED_CURSORS = 64
export const MAX_PENDING_DELIVERIES = 16

export function setBoundedThreadEntry<T>(
  entries: Map<string, T>, threadId: string, value: T, limit: number, active: string | null,
) {
  entries.set(threadId, value)
  while (entries.size > limit) {
    const oldest = [...entries.keys()].find(id => id !== active)
    if (oldest === undefined) return
    entries.delete(oldest)
  }
}

const terminal = new Set(['cancelled', 'failed', 'idle', 'completed', 'stopped'])

/** Keep the newest events and the context needed to answer an outstanding interrupt. */
export function boundThreadEvents(events: A3Event[]): A3Event[] {
  if (events.length <= MAX_THREAD_EVENTS) return events
  const approvals = new Map<unknown, A3Event>()
  const questions = new Map<unknown, A3Event>()
  const finished = new Set<string | null>()
  for (const event of events) {
    const { type, payload } = event
    if (type === 'approval_requested' && payload.approval_id) approvals.set(payload.approval_id, event)
    if (type === 'approval_decided') approvals.delete(payload.approval_id)
    if (type === 'question_requested' && payload.question_id) questions.set(payload.question_id, event)
    if (type === 'question_answered') questions.delete(payload.question_id)
    if (type === 'run_state' && terminal.has(String(payload.status))) finished.add(event.run_id)
  }
  const liveApprovals = [...approvals.values()].filter(event => !finished.has(event.run_id))
  const approvalSeqs = new Set(liveApprovals.map(event => event.seq))
  const callIds = new Set(liveApprovals.map(event => event.payload.call_id).filter(Boolean))
  const questionRuns = new Set([...questions.values()].map(event => event.run_id).filter(id => !finished.has(id)))
  const interruptRuns = new Set([...questionRuns, ...liveApprovals.map(event => event.run_id)])
  const required = (event: A3Event) => approvalSeqs.has(event.seq)
    || callIds.has(event.payload.call_id)
    || (questionRuns.has(event.run_id) && ['question_requested', 'question_answered'].includes(event.type))
    || (interruptRuns.has(event.run_id) && event.type === 'user_message')
  const pinned = events.filter(required)
  if (!pinned.length) return events.slice(-MAX_THREAD_EVENTS)
  let room = MAX_THREAD_EVENTS - pinned.length
  const retained = new Set(pinned)
  for (let i = events.length - 1; i >= 0 && room > 0; i--) {
    if (retained.has(events[i])) continue
    retained.add(events[i])
    room--
  }
  return events.filter(event => retained.has(event))
}

export function mergeThreadEvents(threadId: string, current: A3Event[], fresh: A3Event[]) {
  const incoming = fresh.filter(event => event.thread_id === threadId)
  if (!incoming.length) return current
  const last = current.at(-1)
  if ((!last || last.thread_id === threadId && incoming[0].seq > last.seq)
    && incoming.every((event, index) => index === 0 || event.seq > incoming[index - 1].seq))
    return boundThreadEvents([...current, ...incoming])
  const bySeq = new Map(current.filter(event => event.thread_id === threadId).map(event => [event.seq, event]))
  for (const event of incoming) bySeq.set(event.seq, event)
  return boundThreadEvents([...bySeq.values()].sort((a, b) => a.seq - b.seq))
}
