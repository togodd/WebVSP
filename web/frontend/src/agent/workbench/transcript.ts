import type { A3Event } from './api3'

export type ToolRecord = ({ kind: 'tool'; call: A3Event; result?: A3Event }
  | { kind: 'tool'; call?: undefined; result: A3Event }) & { progress?: A3Event }
export type ReplyPart = ToolRecord | { kind: 'event'; event: A3Event }
type RawReply = { kind: 'reply'; key: string; runId: string | null; events: A3Event[] }
type UserMessage = { kind: 'user'; key: string; event: A3Event }

const visibleReplies = new Set([
  'assistant_message', 'reasoning', 'plan', 'tool_call', 'tool_result',
  'approval_requested', 'approval_decided', 'error',
  'question_requested', 'question_answered', 'task_suspended', 'verification_warning',
  'tool_progress',
])

function callId(event: A3Event) {
  const id = event.payload.call_id
  return typeof id === 'string' && id.length ? id : undefined
}

/** Keep the row at the request's position and attach its result without moving adjacent prose. */
function replyParts(events: A3Event[]): ReplyPart[] {
  const seenCalls = new Set<string>()
  const replayedCalls = new Set<number>()
  const calls = events.filter(event => {
    if (event.type !== 'tool_call') return false
    const id = callId(event)
    if (!id) return true
    if (seenCalls.has(id)) {
      replayedCalls.add(event.seq)
      return false
    }
    seenCalls.add(id)
    return true
  })
  const results = events.filter(event => event.type === 'tool_result')
  const paired = new Map<number, A3Event>()
  const claimed = new Set<number>()
  const match = (result: A3Event, candidates: A3Event[]) => {
    if (candidates.length !== 1) return
    paired.set(candidates[0].seq, result)
    claimed.add(result.seq)
  }
  // Reserve exact matches before touching old results without a call ID.
  for (const result of results) {
    const id = callId(result)
    if (id) match(result, calls.filter(call => call.seq < result.seq && callId(call) === id && !paired.has(call.seq)))
  }
  // Older LangChain results only carried a name. Keep ambiguous results visible as their own rows.
  for (const result of results) {
    const name = result.payload.tool
    if (callId(result) || !result.run_id || typeof name !== 'string' || !name) continue
    match(result, calls.filter(call => call.seq < result.seq && call.payload.tool === name && !paired.has(call.seq)))
  }

  const parts: ReplyPart[] = []
  for (const event of events) {
    if (replayedCalls.has(event.seq)) continue
    if (event.type === 'tool_progress') continue
    if (event.type === 'tool_call') parts.push({ kind: 'tool', call: event, result: paired.get(event.seq),
      progress: events.findLast(item => item.type === 'tool_progress' && item.seq > event.seq && callId(item) === callId(event) && !!callId(event)) })
    else if (event.type !== 'tool_result') parts.push({ kind: 'event', event })
    else if (!claimed.has(event.seq)) parts.push({ kind: 'tool', result: event })
  }
  return parts
}

export function buildTranscript(events: readonly A3Event[]) {
  const entries: (UserMessage | RawReply)[] = []
  // A verification_warning and its runtime assistant_message carry the same caveat.
  // Show the machine-readable event once; keep older runtime-only messages visible.
  const warnedRuns = new Set(events.filter(event => event.type === 'verification_warning').map(event => event.run_id))
  let reply: RawReply | undefined
  for (const event of events) {
    const key = `${event.thread_id}:${event.seq}`
    if (event.type === 'user_message') {
      entries.push({ kind: 'user', key, event })
      reply = undefined
      continue
    }
    if (!visibleReplies.has(event.type) && !(event.type === 'run_state' && event.payload.status === 'cancelled')) continue
    if (event.type === 'assistant_message' && event.payload.source === 'runtime' && warnedRuns.has(event.run_id)) continue
    if (!reply || reply.runId !== event.run_id) {
      reply = { kind: 'reply', key, runId: event.run_id, events: [] }
      entries.push(reply)
    }
    reply.events.push(event)
  }
  return entries.map((entry, index) => {
    if (entry.kind === 'user') return entry
    const ended = index < entries.length - 1 || entry.events.some(event =>
      event.type === 'error' || (event.type === 'run_state' && event.payload.status === 'cancelled'))
    return { kind: 'reply' as const, key: entry.key, parts: replyParts(entry.events), ended }
  })
}
