/**
 * Side-effects, progress folding, draft-snapshot retention, and telemetry hydration
 * extracted from `agentStore.ts` to keep the Zustand store lean and cycle-free.
 */
import { enqueueCandidateLiveSync, syncWorkspaceFileFromToolResult } from '../../agent/liveSync'
import { useCandidateView } from '../../agent/candidateView'
import { useAgent } from '../../agent/store'
import { agent3, type A3Event } from '../../agent/workbench/api3'
import { parseSolverProgress } from '../../agent/workbench/solverProgress'
import type { StreamClearTrigger, StreamingDraft } from '../../agent/workbench/streaming'
import {
  normalizeParmDiff,
  type CandidateConvergence,
} from '../../kernel/transport/contractAdapter'
import { asRecord } from '../../lib/records'
import { useLedgerStore } from '../ledger/ledgerStore'
import { useRelayStore } from '../relay/relayStore'
import {
  extractConvergenceAndSha,
  mergeTelemetry,
  STOPPED_RUN_STATUSES,
  type ActiveToolStep,
  type PartialStopText,
  type ReasoningSnapshot,
  type ThreadTelemetry,
  type ToolProgressEntry,
} from './eventDerivation'

const MAX_REASONING_SNAPSHOTS = 64

let ledgerRefreshTimer: number | null = null
const convergenceBySha = new Map<string, CandidateConvergence>()
const CANDIDATE_PRODUCER_TOOLS = new Set([
  'run_python',
  'vsp_edit',
  'vsp_python',
  'design_candidate_create',
])
const WORKSPACE_MUTATION_TOOLS = new Set([
  'fs_write',
  'workspace',
  'workspace_save_candidate',
  'workspace_write_text',
  'workspace_mkdir',
  'workspace_apply_change',
  'workspace_restore',
])

export function clearLedgerRefresh() {
  if (ledgerRefreshTimer !== null) {
    window.clearTimeout(ledgerRefreshTimer)
    ledgerRefreshTimer = null
  }
}

function rememberConvergence(sha: string, conv: CandidateConvergence) {
  convergenceBySha.delete(sha)
  convergenceBySha.set(sha, conv)
  if (convergenceBySha.size > 16) {
    const oldest = convergenceBySha.keys().next().value
    if (oldest) convergenceBySha.delete(oldest)
  }
}

export function inspectEventSideEffects(ev: A3Event, projectId: string | null, refreshLedger = true) {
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
  const parmDiff = tool === 'run_python' || 'parameter_diff_base' in data || 'parameter_readback_status' in data ? [] : normalizeParmDiff({
    parm_diff: data.parm_diff,
    readback: data.readback,
    adv_link_readback: data.adv_link_readback,
  })

  if (refreshLedger && p.ok !== false && Array.isArray(data.approved_pinned_conflicts) && data.approved_pinned_conflicts.length > 0) {
    useRelayStore.getState().applyApprovedPinnedConflicts(data.approved_pinned_conflicts)
  }

  if (sha) {
    if (convergence) rememberConvergence(sha, convergence)
    const patch: Parameters<ReturnType<typeof useCandidateView.getState>['updateSnapshotMeta']>[1] = {}
    if (candRef) patch.candidate_ref = candRef
    if (hasAdvLinks) patch.hasAdvLinks = true
    if (parmDiff.length && p.ok !== false) patch.parmDiff = parmDiff
    const effectiveConv = convergence ?? convergenceBySha.get(sha)
    if (effectiveConv) patch.convergence = effectiveConv

    const viewState = useCandidateView.getState()
    const isCandidateProducer = CANDIDATE_PRODUCER_TOOLS.has(tool) || data.changed === true
    const hasGeometry = Number(data.geometry_count ?? 1) > 0
    if (viewState.digest === sha && (!candRef || !viewState.snapshot?.candidate_ref || candRef === viewState.snapshot.candidate_ref)) {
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
      data.snapshot_unchanged !== true
    ) {
      const label = typeof data.label === 'string' ? data.label : undefined
      enqueueCandidateLiveSync(projectId, candRef, sha, {
        eventSeq: ev.seq, threadId: ev.thread_id, runId: ev.run_id,
        label,
        hints: {
          ...(hasAdvLinks ? { hasAdvLinks: true } : {}),
          ...(parmDiff.length ? { parmDiff } : {}),
          ...(effectiveConv ? { convergence: effectiveConv } : {}),
        },
      })
    }
  }

  const hasWrittenFiles = Array.isArray(data.files_written) && data.files_written.length > 0
  if (refreshLedger && p.ok !== false && projectId && (WORKSPACE_MUTATION_TOOLS.has(tool) || hasWrittenFiles)) {
    void syncWorkspaceFileFromToolResult(projectId, tool, data)
  }

  const shouldRefreshLedger =
    refreshLedger &&
    p.ok !== false &&
    Boolean(projectId) &&
    (tool === 'run_python'
      ? data.ledger_updated === true
      : tool === 'fs_write'
        ? data.action === 'apply_live' || data.action === 'open_model' || data.action === 'save_candidate'
        : /(ledger|candidate|vspaero|compgeom|massprop|spec|evaluat|polar|analysis|study|vsp_analyze|vsp_edit|vsp_python)/i.test(
            tool,
          ))

  if (shouldRefreshLedger && projectId) {
    if (ledgerRefreshTimer !== null) window.clearTimeout(ledgerRefreshTimer)
    ledgerRefreshTimer = window.setTimeout(() => {
      ledgerRefreshTimer = null
      if (useAgent.getState().projectId === projectId) {
        void useLedgerStore.getState().refresh(projectId)
      }
    }, 250)
  }
}

export function foldToolProgressEntry(
  ev: A3Event,
  prevMap: Record<string, ToolProgressEntry>,
  activeToolsById?: Record<string, ActiveToolStep>,
  updatedAt?: number,
): ToolProgressEntry {
  const p = asRecord(ev.payload)
  const detail = String(p.detail ?? p.message ?? p.line ?? '')
  const parsed = parseSolverProgress(detail)
  const hasSolver = Object.values(parsed).some((v) => v !== undefined)
  const callId =
    typeof p.call_id === 'string' && p.call_id
      ? p.call_id
      : (activeToolsById ? Object.keys(activeToolsById).at(-1) : undefined) ?? `seq:${ev.seq}`
  const prev = prevMap[callId]
  return {
    callId,
    tool: String(p.tool ?? prev?.tool ?? 'vsp_analyze'),
    detail,
    solver: hasSolver ? parsed : prev?.solver,
    updatedAt: updatedAt ?? Date.now(),
  }
}

export function buildDraftCapturePatch(
  draft: StreamingDraft,
  trigger: StreamClearTrigger,
  state: {
    lastSeq: number
    optimisticUserText: string | null
    reasoningSnapshots: ReasoningSnapshot[]
    partialStopTexts: PartialStopText[]
  },
): { reasoningSnapshots?: ReasoningSnapshot[]; partialStopTexts?: PartialStopText[] } | null {
  if (trigger.kind === 'manual') return null
  if (trigger.kind === 'stream_reset' && trigger.reason === 'malformed_tool_call') return null

  const now = Date.now()
  const anchorSeq =
    trigger.kind === 'durable'
      ? trigger.event.seq
      : state.optimisticUserText !== null
        ? state.lastSeq + 1.5
        : state.lastSeq + 0.5
  const runId = draft.runId
  const patch: { reasoningSnapshots?: ReasoningSnapshot[]; partialStopTexts?: PartialStopText[] } = {}

  const trimmedReasoning = draft.reasoning.trim()
  if (trimmedReasoning) {
    const durationMs = Math.max(0, now - (draft.reasoningStartedAt ?? draft.startedAt))
    const duplicate = state.reasoningSnapshots.some(
      (s) => s.runId === runId && s.text === trimmedReasoning && Math.abs(s.anchorSeq - anchorSeq) <= 2,
    )
    if (!duplicate) {
      patch.reasoningSnapshots = [
        ...state.reasoningSnapshots,
        { id: `rs:${runId ?? 'live'}:${anchorSeq}:${now}`, runId, anchorSeq, text: trimmedReasoning, durationMs, createdAt: now },
      ].slice(-MAX_REASONING_SNAPSHOTS)
    }
  }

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
    const duplicate = state.partialStopTexts.some((p) => p.runId === runId && p.text === trimmedText)
    if (!duplicate) {
      const reason =
        trigger.kind === 'stream_reset'
          ? trigger.reason || 'cancelled'
          : String(trigger.event.payload.status ?? 'cancelled')
      patch.partialStopTexts = [
        ...state.partialStopTexts,
        { id: `ps:${runId ?? 'live'}:${anchorSeq}:${now}`, runId, anchorSeq, text: trimmedText, reason },
      ].slice(-16)
    }
  }

  return Object.keys(patch).length ? patch : null
}

export async function fetchHydratedTelemetry(
  threadId: string,
  projectId: string | null,
  events: A3Event[],
  fallbackBudget: number,
): Promise<ThreadTelemetry> {
  const [tr, usg] = await Promise.all([
    agent3.trace(threadId).catch(() => null),
    projectId ? agent3.usage(projectId).catch(() => null) : Promise.resolve(null),
  ])
  const budget = usg?.context_budget || fallbackBudget
  const hydrated = mergeTelemetry(
    events,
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
  return hydrated
}
