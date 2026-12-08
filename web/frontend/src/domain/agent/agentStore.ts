/**
 * Domain Agent Store:
 * Owns threads, cursor-deduplicated durable events, live SSE streaming draft,
 * concurrent active tools (keyed by call_id), folded tool_progress telemetry,
 * ephemeral reasoning snapshots & stopped partial text retention, optimistic Q&A
 * with rollback, anti-zombie stop reconciliation, pending approvals (Contract B),
 * and runtime error classification.
 */
import { create } from 'zustand'
import { useCandidateView } from '../../agent/candidateView'
import { useAgent } from '../../agent/store'
import {
  agent3,
  type A3Attachment,
  type A3Event,
  type A3Question,
  type A3QuestionAnswer,
  type A3Task,
  type A3Thread,
} from '../../agent/workbench/api3'
import { captureBrowserContext } from '../../agent/workbench/browserContext'
import {
  AGENT_EVENT_TYPES,
  EPHEMERAL_SSE_EVENTS,
  type EphemeralSseEvent,
} from '../../agent/workbench/eventTypes'
import {
  readReasoningEffort,
  useReasoning,
  type ReasoningEffort,
} from '../../agent/workbench/reasoning'
import { parseSolverProgress, type SolverProgressSummary } from '../../agent/workbench/solverProgress'
import {
  bufferStreamingDraft,
  type StreamClearTrigger,
  type StreamingDraft,
} from '../../agent/workbench/streaming'
import { useLocale } from '../../i18n'
import {
  classifyRuntimeErrorCode,
  decideApprovalWithReason,
  formatPinnedPromptPrefix,
  normalizeParmDiff,
  type CandidateConvergence,
  type RuntimeErrorKind,
} from '../../kernel/transport/contractAdapter'
import {
  cancelPendingCandidatePreview,
  previewProjectCandidate,
} from '../../kernel/transport/candidateArtifacts'
import { useLedgerStore } from '../ledger/ledgerStore'
import { syncManualBaseline, useRelayStore } from '../relay/relayStore'

const MAX_STORED_EVENTS = 600
const MAX_REASONING_SNAPSHOTS = 64
const STOP_RECONCILE_MS = 6000

const ACTIVE_RUN_STATUSES = new Set(['active', 'running', 'resumed', 'queued'])
const STOPPED_RUN_STATUSES = new Set(['cancelled', 'stopped', 'paused', 'suspended', 'waiting_browser'])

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

const DEFAULT_CONTEXT_BUDGET = 110_000

const emptyTelemetry = (contextBudget = DEFAULT_CONTEXT_BUDGET): ThreadTelemetry => ({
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

function mergeTelemetry(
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

interface AgentStoreState {
  threads: A3Thread[]
  activeThreadId: string | null
  events: A3Event[]
  lastSeq: number
  optimisticUserText: string | null
  optimisticAnswers: Record<string, A3QuestionAnswer>
  streaming: StreamingDraft | null
  reasoningSnapshots: ReasoningSnapshot[]
  partialStopTexts: PartialStopText[]
  toolProgressByCallId: Record<string, ToolProgressEntry>
  activeToolsById: Record<string, ActiveToolStep>
  activeTool: ActiveToolStep | null
  task: A3Task | null
  runActive: boolean
  stopping: boolean
  sseConnected: boolean
  loadingThread: boolean
  pendingApprovals: PendingApproval[]
  pendingQuestions: A3Question[]
  lastError: AgentRuntimeError | null
  attachments: A3Attachment[]
  reasoningEffort: ReasoningEffort
  telemetry: ThreadTelemetry

  setReasoningEffort: (effort: ReasoningEffort) => void
  resetForProjectSwitch: () => void
  loadThreads: (projectId: string) => Promise<void>
  selectThread: (threadId: string) => Promise<void>
  createThread: (projectId: string, title?: string) => Promise<A3Thread | null>
  renameThread: (threadId: string, title: string) => Promise<boolean>
  deleteThread: (threadId: string) => Promise<boolean>
  sendTurn: (text: string) => Promise<boolean>
  stopRun: (mode?: 'pause' | 'stop') => Promise<void>
  resumeRun: () => Promise<void>
  decideApproval: (
    approvalId: string,
    approved: boolean,
    scope?: 'once' | 'thread' | 'project',
    reason?: string,
  ) => Promise<void>
  answerQuestion: (questionId: string, answer: A3QuestionAnswer) => Promise<void>
  attachFile: (file: File) => Promise<void>
  removeAttachment: (id: string) => void
  clearError: () => void
  reconnectStream: () => void
  disconnect: () => void
}

let activeEventSource: EventSource | null = null
let activeDraftBuffer: ReturnType<typeof bufferStreamingDraft> | null = null
let activeStreamThreadId: string | null = null
let ledgerRefreshTimer: number | null = null
let stopReconcileTimer: number | null = null

function clearStopReconcile() {
  if (stopReconcileTimer !== null) {
    window.clearTimeout(stopReconcileTimer)
    stopReconcileTimer = null
  }
}

function closeStream() {
  clearStopReconcile()
  if (activeEventSource) {
    activeEventSource.close()
    activeEventSource = null
  }
  if (activeDraftBuffer) {
    activeDraftBuffer.clear()
    activeDraftBuffer = null
  }
  activeStreamThreadId = null
}

function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {}
}

function deriveFromEvents(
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
        // Any unanswered question from an earlier turn is superseded by a new user turn.
        questions = []
        break
      }
      case 'run_state': {
        // Metadata-only run_state events (e.g. {engine: 'langchain'}, {tool_surface: 'platform-v4'})
        // carry no status field and must not clear runActive or wipe active tool cards.
        if (typeof p.status !== 'string' || !p.status.trim()) break
        const st = p.status.trim()
        runActive = ACTIVE_RUN_STATUSES.has(st)
        if (!runActive) {
          for (const k of Object.keys(activeToolsById)) delete activeToolsById[k]
          // Backend stop_runs expires open questions in SQLite without emitting question_answered.
          if (st === 'cancelled' || st === 'stopped' || st === 'failed' || st === 'error') {
            questions = []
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
          task = { ...prevTask, status: 'paused' }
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
          activeToolsById[callId] = {
            callId,
            tool,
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

  // Sync latest folded toolProgressByCallId onto still-running tools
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

const autoPreviewInFlight = new Set<string>()
const convergenceBySha = new Map<string, CandidateConvergence>()
const CANDIDATE_PRODUCER_TOOLS = new Set([
  'vsp_edit',
  'vsp_python',
  'vsp_study',
  'design_candidate_create',
])

function rememberConvergence(sha: string, conv: CandidateConvergence) {
  convergenceBySha.delete(sha)
  convergenceBySha.set(sha, conv)
  if (convergenceBySha.size > 16) {
    const oldest = convergenceBySha.keys().next().value
    if (oldest) convergenceBySha.delete(oldest)
  }
}

function classifyConvergence(status: unknown, maxLogRes: number | undefined): CandidateConvergence | undefined {
  if (status === 'invalid_nonphysical') {
    return { grade: 'invalid', ...(typeof maxLogRes === 'number' ? { max_log10_residual: maxLogRes } : {}) }
  }
  if (typeof maxLogRes !== 'number' || !Number.isFinite(maxLogRes)) return undefined
  const grade = maxLogRes <= -2 ? 'standard' : maxLogRes <= -0.05 ? 'exploratory' : 'unconverged'
  return { grade, max_log10_residual: maxLogRes }
}

function extractConvergenceAndSha(data: Record<string, unknown>): {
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

function inspectEventSideEffects(ev: A3Event, projectId: string | null, refreshLedger = true) {
  if (ev.type !== 'tool_result') return
  const p = asRecord(ev.payload)
  const tool = String(p.tool ?? p.name ?? '')
  const data = asRecord(p.data)

  const { sha, convergence } = extractConvergenceAndSha(data)
  const candRef = typeof data.candidate_ref === 'string' ? data.candidate_ref : undefined
  const cfgCounts = asRecord(data.configuration_counts)
  const hasAdvLinks = Boolean(
    data.has_adv_links ||
      (typeof cfgCounts.adv_links === 'number' && cfgCounts.adv_links > 0) ||
      (Array.isArray(data.adv_link_readback) && data.adv_link_readback.length > 0),
  )
  const parmDiff = normalizeParmDiff({
    parm_diff: data.parm_diff,
    readback: data.readback,
    adv_link_readback: data.adv_link_readback,
  })

  if (sha) {
    if (convergence) rememberConvergence(sha, convergence)
    const patch: Parameters<ReturnType<typeof useCandidateView.getState>['updateSnapshotMeta']>[1] = {}
    if (candRef) patch.candidate_ref = candRef
    if (hasAdvLinks) patch.hasAdvLinks = true
    if (parmDiff.length) patch.parmDiff = parmDiff
    const effectiveConv = convergence ?? convergenceBySha.get(sha)
    if (effectiveConv) patch.convergence = effectiveConv

    const viewState = useCandidateView.getState()
    const isCandidateProducer = CANDIDATE_PRODUCER_TOOLS.has(tool) || data.changed === true
    const hasGeometry = Number(data.geometry_count ?? 1) > 0
    if (viewState.digest === sha) {
      if (Object.keys(patch).length) viewState.updateSnapshotMeta(sha, patch)
    } else if (
      refreshLedger &&
      p.ok !== false &&
      isCandidateProducer &&
      hasGeometry &&
      projectId &&
      candRef &&
      data.no_change !== true &&
      data.no_new_version !== true &&
      data.snapshot_unchanged !== true &&
      !autoPreviewInFlight.has(sha)
    ) {
      // Native Sidecar executions bypass designBridge.ts; auto-preview newly built candidates
      // so FloatingActionPill, AdvLink protection, and 3D overlay stay 1:1 with Browser WASM.
      autoPreviewInFlight.add(sha)
      void previewProjectCandidate(projectId, candRef, {
        ...(hasAdvLinks ? { hasAdvLinks: true } : {}),
        ...(parmDiff.length ? { parmDiff } : {}),
        ...(effectiveConv ? { convergence: effectiveConv } : {}),
      })
        .catch(() => {
          /* best-effort auto-preview; user can still click DeliverableStrip */
        })
        .finally(() => {
          autoPreviewInFlight.delete(sha)
          const latestConv = convergenceBySha.get(sha)
          if (latestConv && useCandidateView.getState().digest === sha) {
            useCandidateView.getState().updateSnapshotMeta(sha, { convergence: latestConv })
          }
        })
    }
  }

  if (
    refreshLedger &&
    projectId &&
    /(ledger|candidate|vspaero|compgeom|massprop|spec|evaluat|polar|analysis|study|vsp_analyze)/i.test(tool)
  ) {
    if (ledgerRefreshTimer !== null) window.clearTimeout(ledgerRefreshTimer)
    ledgerRefreshTimer = window.setTimeout(() => {
      ledgerRefreshTimer = null
      void useLedgerStore.getState().refresh(projectId)
    }, 250)
  }
}

export const useAgentStore = create<AgentStoreState>((set, get) => {
  const captureBeforeDraftClear = (draft: StreamingDraft, trigger: StreamClearTrigger) => {
    if (trigger.kind === 'manual') return
    if (trigger.kind === 'stream_reset' && trigger.reason === 'malformed_tool_call') return

    const now = Date.now()
    const currentLastSeq = get().lastSeq
    const anchorSeq = trigger.kind === 'durable' ? trigger.event.seq : currentLastSeq + 0.5
    const runId = draft.runId

    // 1. Preserve non-empty interleaved reasoning snapshot idempotently
    const trimmedReasoning = draft.reasoning.trim()
    if (trimmedReasoning) {
      const durationMs = Math.max(0, now - (draft.reasoningStartedAt ?? draft.startedAt))
      const existing = get().reasoningSnapshots
      const duplicate = existing.some(
        (s) =>
          s.runId === runId &&
          s.text === trimmedReasoning &&
          Math.abs(s.anchorSeq - anchorSeq) <= 2,
      )
      if (!duplicate) {
        const snap: ReasoningSnapshot = {
          id: `rs:${runId ?? 'live'}:${anchorSeq}:${now}`,
          runId,
          anchorSeq,
          text: trimmedReasoning,
          durationMs,
          createdAt: now,
        }
        const nextSnaps = [...existing, snap].slice(-MAX_REASONING_SNAPSHOTS)
        set({ reasoningSnapshots: nextSnaps })
      }
    }

    // 2. Preserve partial streamed assistant text ONLY when cancelled / stopped / failed / paused
    const trimmedText = draft.text.trim()
    const isStopTrigger =
      (trigger.kind === 'stream_reset' &&
        (trigger.reason === 'cancelled' || trigger.reason === 'suspended' || trigger.reason === 'stopped')) ||
      (trigger.kind === 'durable' &&
        trigger.event.type === 'run_state' &&
        (STOPPED_RUN_STATUSES.has(String(trigger.event.payload.status ?? '')) ||
          String(trigger.event.payload.status ?? '') === 'failed' ||
          String(trigger.event.payload.status ?? '') === 'error'))

    if (trimmedText && isStopTrigger) {
      const existing = get().partialStopTexts
      const duplicate = existing.some(
        (p) => p.runId === runId && p.text === trimmedText,
      )
      if (!duplicate) {
        const reason =
          trigger.kind === 'stream_reset'
            ? trigger.reason || 'cancelled'
            : String(trigger.event.payload.status ?? 'cancelled')
        set({
          partialStopTexts: [
            ...existing,
            {
              id: `ps:${runId ?? 'live'}:${anchorSeq}:${now}`,
              runId,
              anchorSeq,
              text: trimmedText,
              reason,
            },
          ].slice(-16),
        })
      }
    }
  }

  const appendEvents = (incoming: A3Event[]) => {
    if (!incoming.length) return
    const state = get()
    const current = state.events
    const seen = new Set(current.map((e) => e.seq))
    const merged = [...current]
    const nextProgress = { ...state.toolProgressByCallId }
    let nextOptAnswers = state.optimisticAnswers
    let maxSeq = state.lastSeq
    const projectId = useAgent.getState().projectId
    let sawUserMessage = false
    let progressChanged = false

    for (const ev of incoming) {
      if (ev.seq > maxSeq) maxSeq = ev.seq
      const p = asRecord(ev.payload)

      // Fold high-frequency tool_progress into a per-call_id map so it NEVER evicts messages from the 600-event ring.
      if (ev.type === 'tool_progress') {
        const detail = String(p.detail ?? p.message ?? p.line ?? '')
        const parsed = parseSolverProgress(detail)
        const hasSolver = Object.values(parsed).some((v) => v !== undefined)
        const callId =
          typeof p.call_id === 'string' && p.call_id
            ? p.call_id
            : Object.keys(state.activeToolsById).at(-1) ?? `seq:${ev.seq}`
        const prev = nextProgress[callId]
        nextProgress[callId] = {
          callId,
          tool: String(p.tool ?? prev?.tool ?? 'vsp_analyze'),
          detail,
          solver: hasSolver ? parsed : prev?.solver,
          updatedAt: Date.now(),
        }
        progressChanged = true
        continue
      }

      if (seen.has(ev.seq)) continue
      seen.add(ev.seq)
      merged.push(ev)
      if (ev.type === 'user_message') sawUserMessage = true
      if (ev.type === 'question_answered') {
        const qid = String(p.question_id ?? p.id ?? '')
        if (qid && nextOptAnswers[qid]) {
          const copy = { ...nextOptAnswers }
          delete copy[qid]
          nextOptAnswers = copy
        }
      }
      inspectEventSideEffects(ev, projectId, true)
    }

    if (merged.length === current.length && !progressChanged && maxSeq === state.lastSeq) return

    merged.sort((a, b) => a.seq - b.seq)
    const bounded = merged.length > MAX_STORED_EVENTS ? merged.slice(-MAX_STORED_EVENTS) : merged
    const derived = deriveFromEvents(bounded, nextProgress, nextOptAnswers)
    if (!derived.runActive) clearStopReconcile()

    const prevRunActive = state.runActive
    const nextTelemetry = mergeTelemetry(bounded, state.telemetry.contextBudget)
    set({
      events: bounded,
      lastSeq: maxSeq,
      ...(sawUserMessage ? { optimisticUserText: null } : {}),
      optimisticAnswers: nextOptAnswers,
      toolProgressByCallId: nextProgress,
      pendingApprovals: derived.approvals,
      pendingQuestions: derived.questions,
      runActive: derived.runActive,
      stopping: derived.runActive ? get().stopping : false,
      lastError: derived.lastError,
      activeToolsById: derived.activeToolsById,
      activeTool: derived.activeTool,
      task: derived.task ?? get().task,
      telemetry: {
        ...nextTelemetry,
        promptTokens: Math.max(nextTelemetry.promptTokens, state.telemetry.promptTokens),
        completionTokens: Math.max(nextTelemetry.completionTokens, state.telemetry.completionTokens),
        cachedTokens: Math.max(nextTelemetry.cachedTokens, state.telemetry.cachedTokens),
        stepCount: Math.max(nextTelemetry.stepCount, state.telemetry.stepCount),
      },
    })
    if (prevRunActive && !derived.runActive && state.activeThreadId) {
      const tid = state.activeThreadId
      const pid = useAgent.getState().projectId
      void Promise.all([
        agent3.trace(tid).catch(() => null),
        pid ? agent3.usage(pid).catch(() => null) : Promise.resolve(null),
      ]).then(([tr, usg]) => {
        if (get().activeThreadId !== tid) return
        const budget = usg?.context_budget || get().telemetry.contextBudget
        const hydrated = mergeTelemetry(
          get().events,
          budget,
          tr
            ? {
                prompt: tr.summary.prompt_tokens,
                completion: tr.summary.completion_tokens,
                cached: tr.summary.cached_tokens,
                steps: tr.summary.step_count,
              }
            : undefined,
        )
        if (!hydrated.lastPromptTokens && usg?.last_prompt_tokens) {
          hydrated.lastPromptTokens = usg.last_prompt_tokens
        }
        set({ telemetry: hydrated })
      })
    }
  }

  const openStream = (threadId: string, afterSeq: number) => {
    closeStream()
    activeStreamThreadId = threadId
    const draftBuffer = bufferStreamingDraft(
      threadId,
      (streaming) => {
        if (activeStreamThreadId === threadId) set({ streaming })
      },
      undefined,
      (draft, trigger) => {
        if (activeStreamThreadId === threadId) captureBeforeDraftClear(draft, trigger)
      },
    )
    activeDraftBuffer = draftBuffer

    const url = agent3.streamUrl(threadId, afterSeq)
    const es = new EventSource(url)
    activeEventSource = es
    let openedOnce = false

    es.onopen = () => {
      if (activeEventSource !== es) return
      set({ sseConnected: true })
      if (openedOnce && get().runActive) {
        // Silent incremental reconciliation after SSE reconnect (e.g. 60s idle drop)
        void agent3
          .thread(threadId)
          .then((res) => {
            if (get().activeThreadId !== threadId) return
            const after = get().lastSeq
            const fresh = res.events.filter((e) => e.seq > after)
            if (fresh.length) appendEvents(fresh)
            const status = String(res.thread?.status ?? '')
            if (!ACTIVE_RUN_STATUSES.has(status)) {
              clearStopReconcile()
              set({ runActive: false, stopping: false, activeToolsById: {}, activeTool: null })
            }
          })
          .catch(() => {})
      }
      openedOnce = true
    }
    es.onerror = () => {
      if (activeEventSource === es) set({ sseConnected: false })
    }

    for (const type of AGENT_EVENT_TYPES) {
      es.addEventListener(type, (raw) => {
        try {
          const ev = JSON.parse((raw as MessageEvent).data) as A3Event
          if (ev.thread_id !== threadId) return
          draftBuffer.onDurable(ev)
          appendEvents([ev])
        } catch {
          /* ignore malformed frame */
        }
      })
    }

    for (const type of EPHEMERAL_SSE_EVENTS) {
      es.addEventListener(type, (raw) => {
        try {
          const payload = JSON.parse((raw as MessageEvent).data) as Record<string, unknown>
          draftBuffer.onEphemeral(type as EphemeralSseEvent, payload)
        } catch {
          /* ignore */
        }
      })
    }
  }

  return {
    threads: [],
    activeThreadId: null,
    events: [],
    lastSeq: 0,
    optimisticUserText: null,
    optimisticAnswers: {},
    streaming: null,
    reasoningSnapshots: [],
    partialStopTexts: [],
    toolProgressByCallId: {},
    activeToolsById: {},
    activeTool: null,
    task: null,
    runActive: false,
    stopping: false,
    sseConnected: false,
    loadingThread: false,
    pendingApprovals: [],
    pendingQuestions: [],
    lastError: null,
    attachments: [],
    reasoningEffort: readReasoningEffort(),
    telemetry: emptyTelemetry(),

    setReasoningEffort: (reasoningEffort) => {
      useReasoning.getState().setEffort(reasoningEffort)
      set({ reasoningEffort })
    },

    resetForProjectSwitch: () => {
      closeStream()
      cancelPendingCandidatePreview()
      set({
        threads: [],
        activeThreadId: null,
        loadingThread: false,
        events: [],
        lastSeq: 0,
        optimisticUserText: null,
        optimisticAnswers: {},
        streaming: null,
        reasoningSnapshots: [],
        partialStopTexts: [],
        toolProgressByCallId: {},
        activeToolsById: {},
        activeTool: null,
        task: null,
        runActive: false,
        stopping: false,
        pendingApprovals: [],
        pendingQuestions: [],
        lastError: null,
        attachments: [],
        telemetry: emptyTelemetry(),
      })
    },

    loadThreads: async (projectId) => {
      if (!projectId) return
      try {
        const threads = await agent3.threads(projectId)
        set({ threads })
        const current = get().activeThreadId
        if (current && threads.some((t) => t.id === current)) return
        let savedTid: string | null = null
        try {
          savedTid = localStorage.getItem(`webvsp.agent3.thread.${projectId}`)
        } catch {
          savedTid = null
        }
        const preferred = savedTid ? threads.find((t) => t.id === savedTid) : null
        if (preferred) {
          await get().selectThread(preferred.id)
        } else if (threads.length > 0) {
          await get().selectThread(threads[0].id)
        } else {
          const isZh = useLocale.getState().locale === 'zh'
          const created = await get().createThread(projectId, isZh ? '设计会话' : 'Design session')
          if (created) await get().selectThread(created.id)
        }
      } catch (err) {
        set({
          lastError: {
            message: err instanceof Error ? err.message : String(err),
            kind: classifyRuntimeErrorCode(err),
          },
        })
      }
    },

    selectThread: async (threadId) => {
      closeStream()
      cancelPendingCandidatePreview()
      const activeProjectId = useAgent.getState().projectId
      try {
        localStorage.setItem('webvsp.agent3.thread', threadId)
        if (activeProjectId) localStorage.setItem(`webvsp.agent3.thread.${activeProjectId}`, threadId)
      } catch {
        /* ignore */
      }
      set({
        activeThreadId: threadId,
        loadingThread: true,
        events: [],
        lastSeq: 0,
        optimisticUserText: null,
        optimisticAnswers: {},
        streaming: null,
        reasoningSnapshots: [],
        partialStopTexts: [],
        toolProgressByCallId: {},
        activeToolsById: {},
        activeTool: null,
        pendingApprovals: [],
        pendingQuestions: [],
        runActive: false,
        stopping: false,
        lastError: null,
        attachments: [],
        telemetry: emptyTelemetry(get().telemetry.contextBudget),
      })
      try {
        const activePid = useAgent.getState().projectId
        const [{ events }, taskRes, traceRes, usageRes] = await Promise.all([
          agent3.thread(threadId),
          agent3.engineeringTask(threadId).catch(() => ({ task: null })),
          agent3.trace(threadId).catch(() => null),
          activePid ? agent3.usage(activePid).catch(() => null) : Promise.resolve(null),
        ])
        if (get().activeThreadId !== threadId) return
        const sorted = [...events].sort((a, b) => a.seq - b.seq)
        const maxSeq = sorted.at(-1)?.seq ?? 0
        const progressMap: Record<string, ToolProgressEntry> = {}
        const durableNonProgress: A3Event[] = []
        for (const ev of sorted) {
          if (ev.type === 'tool_progress') {
            const p = asRecord(ev.payload)
            const detail = String(p.detail ?? p.message ?? p.line ?? '')
            const parsed = parseSolverProgress(detail)
            const hasSolver = Object.values(parsed).some((v) => v !== undefined)
            const callId = typeof p.call_id === 'string' && p.call_id ? p.call_id : `seq:${ev.seq}`
            const prev = progressMap[callId]
            progressMap[callId] = {
              callId,
              tool: String(p.tool ?? prev?.tool ?? 'vsp_analyze'),
              detail,
              solver: hasSolver ? parsed : prev?.solver,
              updatedAt: Date.parse(ev.created_at) || Date.now(),
            }
          } else {
            durableNonProgress.push(ev)
          }
        }
        const bounded =
          durableNonProgress.length > MAX_STORED_EVENTS
            ? durableNonProgress.slice(-MAX_STORED_EVENTS)
            : durableNonProgress
        const projectId = useAgent.getState().projectId
        for (const ev of bounded.slice(-24)) {
          inspectEventSideEffects(ev, projectId, false)
        }
        const derived = deriveFromEvents(bounded, progressMap, {})
        const budget = usageRes?.context_budget || DEFAULT_CONTEXT_BUDGET
        const telemetry = mergeTelemetry(
          bounded,
          budget,
          traceRes
            ? {
                prompt: traceRes.summary.prompt_tokens,
                completion: traceRes.summary.completion_tokens,
                cached: traceRes.summary.cached_tokens,
                steps: traceRes.summary.step_count,
              }
            : undefined,
        )
        set({
          events: bounded,
          lastSeq: maxSeq,
          toolProgressByCallId: progressMap,
          task: taskRes.task ?? derived.task,
          pendingApprovals: derived.approvals,
          pendingQuestions: derived.questions,
          runActive: derived.runActive,
          lastError: derived.lastError,
          activeToolsById: derived.activeToolsById,
          activeTool: derived.activeTool,
          telemetry,
          loadingThread: false,
        })
        openStream(threadId, maxSeq)
      } catch (err) {
        set({
          loadingThread: false,
          lastError: {
            message: err instanceof Error ? err.message : String(err),
            kind: classifyRuntimeErrorCode(err),
          },
        })
      }
    },

    createThread: async (projectId, title) => {
      if (!projectId) return null
      try {
        const isZh = useLocale.getState().locale === 'zh'
        const created = await agent3.createThread(
          projectId,
          title ?? (isZh ? '新设计会话' : 'New design session'),
        )
        set((s) => ({ threads: [created, ...s.threads.filter((t) => t.id !== created.id)] }))
        return created
      } catch (err) {
        set({
          lastError: {
            message: err instanceof Error ? err.message : String(err),
            kind: classifyRuntimeErrorCode(err),
          },
        })
        return null
      }
    },

    renameThread: async (threadId, title) => {
      const trimmed = title.trim()
      if (!trimmed) return false
      try {
        const updated = await agent3.rename(threadId, trimmed)
        set((s) => ({ threads: s.threads.map((t) => (t.id === threadId ? updated : t)), lastError: null }))
        return true
      } catch (err) {
        set({
          lastError: {
            message: err instanceof Error ? err.message : String(err),
            kind: classifyRuntimeErrorCode(err),
          },
        })
        return false
      }
    },

    deleteThread: async (threadId) => {
      try {
        await agent3.remove(threadId)
        const remaining = get().threads.filter((t) => t.id !== threadId)
        set({ threads: remaining, lastError: null })
        if (get().activeThreadId === threadId) {
          if (remaining[0]) {
            await get().selectThread(remaining[0].id)
          } else {
            closeStream()
            set({ activeThreadId: null, events: [], lastSeq: 0, task: null })
          }
        }
        return true
      } catch (err) {
        set({
          lastError: {
            message: err instanceof Error ? err.message : String(err),
            kind: classifyRuntimeErrorCode(err),
          },
        })
        return false
      }
    },

    sendTurn: async (rawText) => {
      const trimmed = rawText.trim()
      if (!trimmed || get().runActive || get().stopping) return false
      const { projectId } = useAgent.getState()
      let threadId = get().activeThreadId
      if (!threadId && projectId) {
        const created = await get().createThread(projectId)
        if (!created) return false
        threadId = created.id
        await get().selectThread(threadId)
      }
      if (!threadId) return false

      const zh = useLocale.getState().locale === 'zh'
      const pinnedList = Object.values(useRelayStore.getState().pinned)
      // Always keep the concise human-readable pinned prefix for chat transparency & Contract A,
      // while captureBrowserContext() ALSO sends structured `ui_context.pinned_parms`.
      const prefix = formatPinnedPromptPrefix(pinnedList, zh)
      const finalText = `${prefix}${trimmed}`

      const attachmentIds = get().attachments.map((a) => a.attachment_id)
      const clientMessageId =
        typeof crypto !== 'undefined' && 'randomUUID' in crypto
          ? crypto.randomUUID()
          : `msg-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`

      clearStopReconcile()
      set({ runActive: true, stopping: false, lastError: null, optimisticUserText: trimmed })
      try {
        const uiContext = await captureBrowserContext().catch(() => undefined)
        const res = await agent3.turn(
          threadId,
          finalText,
          clientMessageId,
          attachmentIds,
          uiContext,
          useReasoning.getState().userSelected ? get().reasoningEffort : undefined,
        )
        // Only advance the manual-edit baseline after the backend durably accepted the turn.
        void syncManualBaseline().catch(() => {})
        set({ attachments: [] })
        if (res.message) appendEvents([res.message])
        else set({ optimisticUserText: null })
        return true
      } catch (err) {
        set({
          runActive: false,
          optimisticUserText: null,
          lastError: {
            message: err instanceof Error ? err.message : String(err),
            kind: classifyRuntimeErrorCode(err),
          },
        })
        return false
      }
    },

    stopRun: async (mode = 'stop') => {
      const threadId = get().activeThreadId
      if (!threadId || get().stopping) return
      set({ stopping: true })
      clearStopReconcile()

      // Anti-zombie safety reconciliation: if SSE misses the terminal run_state, sync incrementally after 6s.
      stopReconcileTimer = window.setTimeout(() => {
        stopReconcileTimer = null
        if (get().activeThreadId !== threadId) return
        if (!get().stopping && !get().runActive) return
        void agent3
          .thread(threadId)
          .then((res) => {
            if (get().activeThreadId !== threadId) return
            const after = get().lastSeq
            const fresh = res.events.filter((e) => e.seq > after)
            if (fresh.length) appendEvents(fresh)
            const status = String(res.thread?.status ?? '')
            if (!ACTIVE_RUN_STATUSES.has(status)) {
              set({ runActive: false, stopping: false, activeToolsById: {}, activeTool: null })
            }
          })
          .catch(() => {
            if (get().activeThreadId === threadId) set({ stopping: false })
          })
      }, STOP_RECONCILE_MS)

      try {
        await agent3.stop(threadId, mode)
      } catch (err) {
        clearStopReconcile()
        set({
          stopping: false,
          lastError: {
            message: err instanceof Error ? err.message : String(err),
            kind: classifyRuntimeErrorCode(err),
          },
        })
      }
    },

    resumeRun: async () => {
      const threadId = get().activeThreadId
      if (!threadId) return
      clearStopReconcile()
      set({ runActive: true, stopping: false, lastError: null })
      try {
        await agent3.resume(threadId)
      } catch (err) {
        set({
          runActive: false,
          lastError: {
            message: err instanceof Error ? err.message : String(err),
            kind: classifyRuntimeErrorCode(err),
          },
        })
      }
    },

    decideApproval: async (approvalId, approved, scope = 'once', reason) => {
      const prevApprovals = get().pendingApprovals
      set((s) => ({
        pendingApprovals: s.pendingApprovals.filter((a) => a.id !== approvalId),
        runActive: true,
        lastError: null,
      }))
      try {
        await decideApprovalWithReason(approvalId, approved, scope, reason)
      } catch (err) {
        set({
          pendingApprovals: prevApprovals,
          runActive: false,
          lastError: {
            message: err instanceof Error ? err.message : String(err),
            kind: classifyRuntimeErrorCode(err),
          },
        })
      }
    },

    answerQuestion: async (questionId, answer) => {
      const prevQuestions = get().pendingQuestions
      set((s) => ({
        pendingQuestions: s.pendingQuestions.filter((q) => q.question_id !== questionId),
        optimisticAnswers: { ...s.optimisticAnswers, [questionId]: answer },
        runActive: true,
        lastError: null,
      }))
      try {
        await agent3.answerQuestion(questionId, answer)
      } catch (err) {
        set((s) => {
          const nextOpt = { ...s.optimisticAnswers }
          delete nextOpt[questionId]
          return {
            pendingQuestions: prevQuestions,
            optimisticAnswers: nextOpt,
            runActive: false,
            lastError: {
              message: err instanceof Error ? err.message : String(err),
              kind: classifyRuntimeErrorCode(err),
            },
          }
        })
      }
    },

    attachFile: async (file) => {
      const threadId = get().activeThreadId
      if (!threadId) return
      const uploaded = await agent3.attach(threadId, file)
      set((s) => ({ attachments: [...s.attachments, uploaded] }))
    },

    removeAttachment: (id) =>
      set((s) => ({ attachments: s.attachments.filter((a) => a.attachment_id !== id) })),

    clearError: () => set({ lastError: null }),

    reconnectStream: () => {
      const threadId = get().activeThreadId
      if (threadId) openStream(threadId, get().lastSeq)
    },

    disconnect: () => {
      closeStream()
      set({ sseConnected: false })
    },
  }
})

useReasoning.subscribe((state) => {
  if (useAgentStore.getState().reasoningEffort !== state.effort) {
    useAgentStore.setState({ reasoningEffort: state.effort })
  }
})
