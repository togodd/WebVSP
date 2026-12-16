/**
 * Pure event-stream derivation, telemetry aggregation, and solver convergence extraction.
 * Separated from `agentStore.ts` to keep the Zustand runtime store lean and acyclic.
 */
import type { A3Event, A3Question, A3QuestionAnswer, A3Task } from '../../agent/workbench/api3'
import { parseSolverProgress, type SolverProgressSummary } from '../../agent/workbench/solverProgress'
import {
  classifyRuntimeErrorCode,
  type CandidateConvergence,
  type RuntimeErrorKind,
} from '../../kernel/transport/contractAdapter'
import { asRecord } from '../../lib/records'

export const ACTIVE_RUN_STATUSES = new Set(['active', 'running', 'resumed', 'queued'])
export const STOPPED_RUN_STATUSES = new Set(['cancelled', 'stopped', 'paused', 'suspended', 'waiting_browser'])
export const MAX_TOOL_PROGRESS_ENTRIES = 64

export interface PendingApproval {
  id: string
  tool: string
  reason: string
  args: Record<string, unknown>
  seq: number
}

export interface AgentRuntimeError {
  message: string
  code?: string
  kind: RuntimeErrorKind
  seq?: number
}

export interface ActiveToolStep {
  callId: string
  tool: string
  args?: Record<string, unknown>
  detail: string
  solver?: SolverProgressSummary
  startedAt: number
}

export interface ToolProgressEntry {
  callId: string
  tool: string
  detail: string
  solver?: SolverProgressSummary
  updatedAt: number
}

export interface ReasoningSnapshot {
  id: string
  runId: string | null
  anchorSeq: number
  text: string
  durationMs: number
  createdAt: number
}

export interface PartialStopText {
  id: string
  runId: string | null
  anchorSeq: number
  text: string
  reason: string
}

export interface ModelStepTelemetry {
  seq: number
  title: string
  status: string
  promptTokens: number
  completionTokens: number
  cachedTokens: number
  reasoningTokens: number
  durationMs: number
  runId: string | null
}

export interface ThreadTelemetry {
  model: string
  promptTokens: number
  completionTokens: number
  cachedTokens: number
  reasoningTokens: number
  lastPromptTokens: number
  contextBudget: number
  stepCount: number
  steps: ModelStepTelemetry[]
}

export const DEFAULT_CONTEXT_BUDGET = 128_000

export const emptyTelemetry = (contextBudget = DEFAULT_CONTEXT_BUDGET): ThreadTelemetry => ({
  model: '',
  promptTokens: 0,
  completionTokens: 0,
  cachedTokens: 0,
  reasoningTokens: 0,
  lastPromptTokens: 0,
  contextBudget,
  stepCount: 0,
  steps: [],
})

function numOrZero(v: unknown): number {
  return typeof v === 'number' && Number.isFinite(v) && v > 0 ? Math.round(v) : 0
}

export function mergeTelemetry(
  events: A3Event[],
  prevBudget: number,
  traceTotals?: { prompt: number; completion: number; cached: number; steps: number },
): ThreadTelemetry {
  const steps: ModelStepTelemetry[] = []
  let promptTokens = 0
  let completionTokens = 0
  let cachedTokens = 0
  let reasoningTokens = 0
  let lastPromptTokens = 0
  let model = ''
  for (const ev of events) {
    if (ev.type !== 'model_step') continue
    const p = asRecord(ev.payload)
    const pt = numOrZero(p.prompt_tokens)
    const ct = numOrZero(p.completion_tokens)
    const cached = numOrZero(p.cached_tokens)
    const reasoning = numOrZero(p.reasoning_tokens)
    const title = typeof p.title === 'string' && p.title ? p.title : 'LLM'
    if (title !== 'LLM') model = title
    promptTokens += pt
    completionTokens += ct
    cachedTokens += cached
    reasoningTokens += reasoning
    if (pt > 0) lastPromptTokens = pt
    steps.push({
      seq: ev.seq,
      title,
      status: String(p.status ?? 'ok'),
      promptTokens: pt,
      completionTokens: ct,
      cachedTokens: cached,
      reasoningTokens: reasoning,
      durationMs: numOrZero(p.duration_ms),
      runId: ev.run_id ?? null,
    })
  }
  return {
    model,
    promptTokens: Math.max(promptTokens, traceTotals?.prompt ?? 0),
    completionTokens: Math.max(completionTokens, traceTotals?.completion ?? 0),
    cachedTokens: Math.max(cachedTokens, traceTotals?.cached ?? 0),
    reasoningTokens,
    lastPromptTokens,
    contextBudget: prevBudget > 0 ? prevBudget : DEFAULT_CONTEXT_BUDGET,
    stepCount: Math.max(steps.length, traceTotals?.steps ?? 0),
    steps: steps.slice(-24),
  }
}

export function pruneToolProgress(
  map: Record<string, ToolProgressEntry>,
  activeIds?: Record<string, ActiveToolStep>,
): Record<string, ToolProgressEntry> {
  const keys = Object.keys(map)
  if (keys.length <= MAX_TOOL_PROGRESS_ENTRIES) return map
  const sorted = keys
    .map((k) => ({ k, active: Boolean(activeIds?.[k]), ts: map[k]?.updatedAt ?? 0 }))
    .sort((a, b) => Number(b.active) - Number(a.active) || b.ts - a.ts)
    .slice(0, MAX_TOOL_PROGRESS_ENTRIES)
  const out: Record<string, ToolProgressEntry> = {}
  for (const item of sorted) out[item.k] = map[item.k]
  return out
}

export function deriveFromEvents(
  events: A3Event[],
  toolProgressByCallId: Record<string, ToolProgressEntry>,
  optimisticAnswers: Record<string, A3QuestionAnswer>,
) {
  const decidedIds = new Set<string>()
  const answeredIds = new Set<string>(Object.keys(optimisticAnswers))
  const approvals: PendingApproval[] = []
  let questions: A3Question[] = []
  let runActive = false
  let lastError: AgentRuntimeError | null = null
  const activeToolsById: Record<string, ActiveToolStep> = {}
  let task: A3Task | null = null
  const getTask = (): A3Task | null => task

  for (const ev of events) {
    const p = asRecord(ev.payload)
    if (ev.type === 'approval_decided') {
      const id = String(p.approval_id ?? p.id ?? '')
      if (id) decidedIds.add(id)
    } else if (ev.type === 'question_answered') {
      const id = String(p.question_id ?? p.id ?? '')
      if (id) answeredIds.add(id)
    }
  }

  for (const ev of events) {
    const p = asRecord(ev.payload)
    switch (ev.type) {
      case 'user_message': {
        questions = []
        break
      }
      case 'run_state': {
        if (typeof p.status !== 'string' || !p.status.trim()) break
        const st = p.status.trim()
        runActive = ACTIVE_RUN_STATUSES.has(st)
        if (!runActive) {
          for (const k of Object.keys(activeToolsById)) delete activeToolsById[k]
          if (st === 'cancelled' || st === 'stopped' || st === 'failed' || st === 'error') {
            questions = []
          }
          if (
            st === 'completed' ||
            st === 'idle' ||
            st === 'cancelled' ||
            st === 'stopped' ||
            st === 'failed' ||
            st === 'error'
          ) {
            task = null
          }
        }
        if (st === 'failed' || st === 'error') {
          const msg = String(p.error ?? p.message ?? p.reason ?? 'Run failed')
          lastError = {
            message: msg,
            code: typeof p.code === 'string' ? p.code : undefined,
            kind: classifyRuntimeErrorCode(p.code ?? msg),
            seq: ev.seq,
          }
        } else if (runActive) {
          lastError = null
        }
        break
      }
      case 'task_progress':
      case 'task_suspended': {
        const t = asRecord(p.task)
        const prevTask = getTask()
        if (typeof t.id === 'string') {
          task = t as unknown as A3Task
        } else if (ev.type === 'task_suspended' && prevTask) {
          task = { ...prevTask, status: p.status === 'waiting_browser' ? 'waiting_browser' : 'paused' }
        }
        if (ev.type === 'task_suspended') {
          runActive = false
          for (const k of Object.keys(activeToolsById)) delete activeToolsById[k]
        }
        break
      }
      case 'approval_requested': {
        const id = String(p.approval_id ?? p.id ?? '')
        if (id && !decidedIds.has(id)) {
          approvals.push({
            id,
            tool: String(p.tool ?? p.action ?? 'tool'),
            reason: String(p.reason ?? p.summary ?? ''),
            args: asRecord(p.args ?? p.input),
            seq: ev.seq,
          })
          runActive = false
          for (const k of Object.keys(activeToolsById)) delete activeToolsById[k]
        }
        break
      }
      case 'question_requested': {
        const rawList = Array.isArray(p.questions) ? p.questions : [p]
        let addedAny = false
        for (const item of rawList) {
          const q = asRecord(item)
          const qid = String(q.question_id ?? q.id ?? '')
          if (!qid || answeredIds.has(qid)) continue
          questions.push({
            question_id: qid,
            question: String(q.question ?? q.prompt ?? ''),
            options: Array.isArray(q.options) ? (q.options as A3Question['options']) : [],
            multi_select: Boolean(q.multi_select),
            allow_custom: q.allow_custom !== false,
            required: q.required !== false,
            unit: typeof q.unit === 'string' ? q.unit : null,
            task_id: typeof q.task_id === 'string' ? q.task_id : undefined,
          })
          addedAny = true
        }
        if (addedAny) {
          runActive = false
          for (const k of Object.keys(activeToolsById)) delete activeToolsById[k]
        }
        break
      }
      case 'tool_call': {
        const tool = String(p.tool ?? p.name ?? '')
        if (tool && tool !== 'ask_user') {
          const callId = typeof p.call_id === 'string' && p.call_id ? p.call_id : `seq:${ev.seq}`
          const prog = toolProgressByCallId[callId]
          const args = asRecord(p.args ?? p.input)
          activeToolsById[callId] = {
            callId,
            tool,
            args: Object.keys(args).length ? args : undefined,
            detail: prog?.detail ?? (typeof p.summary === 'string' ? p.summary : ''),
            solver: prog?.solver,
            startedAt: Date.parse(ev.created_at) || Date.now(),
          }
        }
        break
      }
      case 'tool_progress': {
        const detail = String(p.detail ?? p.message ?? p.line ?? '')
        const parsed = parseSolverProgress(detail)
        const hasSolver = Object.values(parsed).some((v) => v !== undefined)
        const rawCallId = typeof p.call_id === 'string' && p.call_id ? p.call_id : null
        const targetId = rawCallId ?? Object.keys(activeToolsById).at(-1)
        if (targetId && activeToolsById[targetId]) {
          const prev = activeToolsById[targetId]
          activeToolsById[targetId] = {
            ...prev,
            detail,
            solver: hasSolver ? parsed : prev.solver,
          }
        }
        break
      }
      case 'tool_result': {
        const rawCallId = typeof p.call_id === 'string' && p.call_id ? p.call_id : null
        if (rawCallId && activeToolsById[rawCallId]) {
          delete activeToolsById[rawCallId]
        } else if (!rawCallId) {
          const tool = String(p.tool ?? p.name ?? '')
          const matchKey = Object.keys(activeToolsById).find((k) => activeToolsById[k].tool === tool)
          if (matchKey) delete activeToolsById[matchKey]
        }
        const data = asRecord(p.data)
        if (p.ok === false && data.code !== 'CANCELLED') {
          const msg = String(p.error ?? data.message ?? p.message ?? 'Tool failed')
          const kind = classifyRuntimeErrorCode(data.code ?? p.code ?? msg)
          if (kind === 'OUTCOME_UNKNOWN' || kind === 'HOST_OFFLINE' || kind === 'PINNED_PARM_VIOLATED') {
            lastError = {
              message: msg,
              code: typeof data.code === 'string' ? data.code : undefined,
              kind,
              seq: ev.seq,
            }
          }
        }
        break
      }
      case 'error': {
        runActive = false
        for (const k of Object.keys(activeToolsById)) delete activeToolsById[k]
        const msg = String(p.error ?? p.message ?? 'Unknown error')
        lastError = {
          message: msg,
          code: typeof p.code === 'string' ? p.code : undefined,
          kind: classifyRuntimeErrorCode(p.code ?? msg),
          seq: ev.seq,
        }
        break
      }
      default:
        break
    }
  }

  for (const [cid, step] of Object.entries(activeToolsById)) {
    const prog = toolProgressByCallId[cid]
    if (prog && prog.detail && prog.detail !== step.detail) {
      activeToolsById[cid] = {
        ...step,
        detail: prog.detail,
        solver: prog.solver ?? step.solver,
      }
    }
  }

  const activeList = Object.values(activeToolsById)
  const activeTool = activeList.length ? activeList[activeList.length - 1] : null

  return { approvals, questions, runActive, lastError, activeToolsById, activeTool, task }
}

export function classifyConvergence(status: unknown, maxLogRes: number | undefined): CandidateConvergence | undefined {
  if (status === 'invalid_nonphysical') {
    return { grade: 'invalid', ...(typeof maxLogRes === 'number' ? { max_log10_residual: maxLogRes } : {}) }
  }
  if (typeof maxLogRes !== 'number' || !Number.isFinite(maxLogRes)) return undefined
  const grade = maxLogRes <= -2 ? 'standard' : maxLogRes <= -0.05 ? 'exploratory' : 'unconverged'
  return { grade, max_log10_residual: maxLogRes }
}

export function extractConvergenceAndSha(data: Record<string, unknown>): {
  sha: string | null
  convergence?: CandidateConvergence
} {
  let sha = typeof data.snapshot_sha256 === 'string' ? data.snapshot_sha256 : null
  const digest = asRecord(data.digest)
  if (!sha && typeof digest.snapshot_sha256 === 'string') sha = digest.snapshot_sha256

  let worstRes: number | undefined
  let anyInvalid = false
  const inspectCandidateHint = (hintObj: Record<string, unknown>, fallbackDigest?: Record<string, unknown>) => {
    if (hintObj.status === 'invalid_nonphysical') anyInvalid = true
    const rawRes =
      typeof hintObj.max_log10_residual === 'number'
        ? hintObj.max_log10_residual
        : fallbackDigest && typeof fallbackDigest.max_log10_residual === 'number'
          ? fallbackDigest.max_log10_residual
          : undefined
    if (typeof rawRes === 'number' && Number.isFinite(rawRes)) {
      worstRes = worstRes === undefined ? rawRes : Math.max(worstRes, rawRes)
    }
  }

  inspectCandidateHint(asRecord(data.convergence_hint ?? digest.convergence_hint), digest)

  if (Array.isArray(data.batch)) {
    for (const rawItem of data.batch) {
      const item = asRecord(rawItem)
      const itemDigest = asRecord(item.digest)
      if (!sha && typeof itemDigest.snapshot_sha256 === 'string') sha = itemDigest.snapshot_sha256
      inspectCandidateHint(asRecord(itemDigest.convergence_hint ?? item.convergence_hint), itemDigest)
      if (Array.isArray(item.convergence)) {
        for (const c of item.convergence) {
          const rec = asRecord(c)
          if (typeof rec.max_log10_residual === 'number' && Number.isFinite(rec.max_log10_residual)) {
            worstRes = worstRes === undefined ? rec.max_log10_residual : Math.max(worstRes, rec.max_log10_residual)
          }
        }
      }
      if (Array.isArray(itemDigest.cases)) {
        for (const c of itemDigest.cases) {
          const rec = asRecord(c)
          if (typeof rec.log10_max_residual === 'number' && Number.isFinite(rec.log10_max_residual)) {
            worstRes = worstRes === undefined ? rec.log10_max_residual : Math.max(worstRes, rec.log10_max_residual)
          }
        }
      }
    }
  }

  const convergence = classifyConvergence(anyInvalid ? 'invalid_nonphysical' : undefined, worstRes)
  return { sha, convergence }
}
