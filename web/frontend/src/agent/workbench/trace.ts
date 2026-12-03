import type { A3Event, ThreadTrace, TraceKind, TraceStep, TraceSummary, TraceTurn } from './api3'

const kinds: Record<string, TraceKind> = {
  model_step: 'llm',
  tool_call: 'tool',
  tool_result: 'tool',
  approval_requested: 'guard',
  approval_decided: 'guard',
  error: 'error',
}
const solvers = new Set(['vsp_analyze', 'vsp_trim', 'vsp_study', 'analysis_run', 'vspaero_run'])
const terminal = new Set(['idle', 'done', 'completed', 'failed', 'paused', 'cancelled', 'stopped'])
const count = (value: unknown) => typeof value === 'number' && Number.isFinite(value) ? Math.max(0, value) : 0
const elapsed = (start: string, end: string) => count(Date.parse(end) - Date.parse(start))

export function modelStepTokens(payload: Record<string, unknown>): number {
  return count(payload.prompt_tokens) + count(payload.completion_tokens)
}

function callKey(run: string | null, id: unknown) {
  return typeof id === 'string' ? JSON.stringify([run, id]) : undefined
}

function stepFromEvent(event: A3Event): TraceStep | undefined {
  const payload = event.payload
  let kind = kinds[event.type]
  if (!kind) return
  const tool = typeof payload.tool === 'string' ? payload.tool : null
  if (kind === 'tool' && tool && solvers.has(tool)) kind = 'solver'
  return {
    id: `${event.thread_id}:${event.seq}`,
    seq: event.seq,
    kind,
    title: typeof payload.title === 'string' ? payload.title : tool ?? event.type.replaceAll('_', ' '),
    tool,
    status: typeof payload.status === 'string' ? payload.status : kind === 'error' || payload.ok === false
      ? 'error' : event.type === 'tool_call' ? 'running' : 'ok',
    duration_ms: count(payload.duration_ms),
    tokens: modelStepTokens(payload),
    cached_tokens: count(payload.cached_tokens),
    input: payload.input ?? payload.args ?? null,
    output: payload.output ?? payload.data ?? payload.summary ?? null,
    context: payload,
  }
}

function summarize(turns: TraceTurn[]): TraceSummary {
  let step_count = 0
  let total_duration_ms = 0
  let prompt_tokens = 0
  let completion_tokens = 0
  let cached_tokens = 0
  for (const turn of turns) {
    total_duration_ms += turn.duration_ms
    step_count += turn.steps.length
    for (const step of turn.steps) {
      if (step.kind !== 'llm') continue
      prompt_tokens += count(step.context.prompt_tokens)
      completion_tokens += count(step.context.completion_tokens)
      cached_tokens += step.cached_tokens
    }
  }
  return {
    total_duration_ms, turn_count: turns.length, step_count, prompt_tokens, completion_tokens, cached_tokens,
    cache_hit_rate: prompt_tokens ? Math.min(1, cached_tokens / prompt_tokens) : 0,
  }
}

/** Extend the server snapshot with unseen events for this thread, including late results. */
export function mergeTrace(threadId: string, saved: ThreadTrace | undefined, events: readonly A3Event[]): ThreadTrace {
  const snapshot = saved?.thread_id === threadId ? saved : undefined
  const turns = snapshot?.turns.map(turn => ({ ...turn, steps: turn.steps.map(step => ({ ...step })) })) ?? []
  const fresh = [...new Map(events.filter(event => event.thread_id === threadId && event.seq > (snapshot?.last_seq ?? 0))
    .map(event => [event.seq, event])).values()].sort((a, b) => a.seq - b.seq)
  let current = turns.at(-1)
  const pending = new Map<string, { step: TraceStep; started?: string }>()
  let ended = false
  for (const step of current?.steps ?? []) {
    const key = callKey(current?.run_id ?? null, step.context.call_id)
    if (step.status === 'running' && key) pending.set(key, { step })
  }
  for (const event of fresh) {
    if (event.type === 'user_message') {
      current = {
        index: turns.length + 1,
        run_id: event.run_id,
        user_text: String(event.payload.text ?? ''),
        started_at: event.created_at,
        duration_ms: 0,
        llm_calls: 0,
        tool_calls: 0,
        solver_calls: 0,
        steps: [],
      }
      turns.push(current)
      pending.clear()
      ended = false
    }
    if (!current || event.type === 'memory_proposed') continue
    if (!ended && (!event.run_id || event.run_id === current.run_id)) {
      current.duration_ms = Math.max(current.duration_ms, elapsed(current.started_at, event.created_at))
      ended = event.type === 'run_state' && terminal.has(String(event.payload.status))
    }
    const next = stepFromEvent(event)
    if (!next) continue
    const key = callKey(event.run_id, event.payload.call_id)
    const call = key && event.type === 'tool_result' ? pending.get(key) : undefined
    if (call && key) {
      const { step, started } = call
      Object.assign(step, next, {
        id: step.id, seq: step.seq, input: step.input,
        duration_ms: event.payload.duration_ms == null && started ? elapsed(started, event.created_at) : next.duration_ms,
        context: { ...step.context, ...next.context, result_seq: event.seq },
      })
      pending.delete(key)
    } else {
      current.steps.push(next)
      current.llm_calls += Number(next.kind === 'llm')
      current.tool_calls += Number(next.kind === 'tool' || next.kind === 'solver')
      current.solver_calls += Number(next.kind === 'solver')
      if (key && event.type === 'tool_call') pending.set(key, { step: next, started: event.created_at })
    }
  }
  return { thread_id: threadId, last_seq: fresh.at(-1)?.seq ?? snapshot?.last_seq ?? 0, turns, summary: summarize(turns) }
}

export function filterTrace(trace: ThreadTrace, kind: TraceKind | 'all', latestOnly: boolean): TraceTurn[] {
  const turns = latestOnly ? trace.turns.slice(-1) : trace.turns
  if (kind === 'all') return turns
  return turns.map(turn => ({ ...turn, steps: turn.steps.filter(step => step.kind === kind) })).filter(turn => turn.steps.length)
}
