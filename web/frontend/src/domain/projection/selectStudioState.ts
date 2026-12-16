/**
 * Pure SSOT State Projection for WebVSP Studio v4.1:
 * Single source of truth driving Topbar constraint pill, 3D FloatingActionPill,
 * Right Wing badges, and Bottom Engineering Deck status — ZERO duplicate priority logic.
 */
import type { ModelTree } from '../../api/types'
import type { CandidateSnapshot } from '../../agent/candidateView'
import type { CandidateUndo } from '../../agent/candidateApply'
import type { ProjectLedger } from '../../agent/transport/ledgerClient'
import type { A3Question, A3Task } from '../../agent/workbench/api3'
import { translate, type Locale } from '../../i18n'
import { describeTool } from './projectConversationTurns'
import {
  evaluateHashAlignedGate,
  type NormalizedGate,
  type PinnedParm,
} from '../../kernel/transport/contractAdapter'
import type { ActiveToolStep, AgentRuntimeError, PendingApproval } from '../agent/agentStore'
import type { ManualEditDiff } from '../relay/relayStore'

export type StudioPhase =
  | 'offline'
  | 'error_unknown'
  | 'error_recoverable'
  | 'approval'
  | 'question'
  | 'paused'
  | 'running'
  | 'zero'
  | 'unconverged'
  | 'stale'
  | 'pending_gate'
  | 'blocked'
  | 'advlink_copy'
  | 'full_model_copy'
  | 'ready'
  | 'applied'

export type ActionPillTone = 'neutral' | 'accent' | 'warning' | 'danger' | 'success'

export interface ActionPillSpec {
  visible: boolean
  tone: ActionPillTone
  label: string
  primaryAction?:
    | 'apply'
    | 'save_copy'
    | 'save_and_open'
    | 'undo'
    | 'stop'
    | 'resume'
    | 'reconnect'
    | 'focus_approval'
    | 'focus_question'
    | 'focus_ai'
    | 'recompute'
    | 'inspect_live'
    | 'open_constraints'
  primaryLabel?: string
  secondaryAction?: 'save_copy' | 'save_and_open' | 'clear_candidate' | 'open_constraints' | 'focus_ai'
  secondaryLabel?: string
  showCompareToggle?: boolean
}

export interface StudioProjectionInput {
  locale: Locale
  engineConnected: boolean
  agentConnected: boolean
  bridgeConnected?: boolean
  sseConnected?: boolean
  tree: ModelTree | null
  candidateLabel: string | null
  candidateDigest: string | null
  candidateSnapshot: CandidateSnapshot | null
  candidateOpened: boolean
  candidateHasMeshes: boolean
  undo: CandidateUndo | null
  previewDiff: ManualEditDiff | null
  pinned: Record<string, PinnedParm>
  ledger: ProjectLedger | null
  runActive: boolean
  stopping: boolean
  task: A3Task | null
  activeTool: ActiveToolStep | null
  pendingApprovals: PendingApproval[]
  pendingQuestions: A3Question[]
  lastError: AgentRuntimeError | null
}

export interface StudioSnapshot {
  phase: StudioPhase
  gate: NormalizedGate
  bridgeConnected: boolean
  sseConnected: boolean
  hasCandidate: boolean
  isStaleCandidate: boolean
  manualEditCount: number
  pinnedCount: number
  hasUnresolvedInterrupt: boolean
  actionPill: ActionPillSpec
}

function countManualEdits(diff: ManualEditDiff | null): number {
  if (!diff) return 0
  return (
    (diff.changed_parms?.length ?? 0) +
    (diff.added_geoms?.length ?? 0) +
    (diff.removed_geoms?.length ?? 0)
  )
}

export function selectStudioState(input: StudioProjectionInput): StudioSnapshot {
  const {
    locale,
    engineConnected,
    agentConnected,
    bridgeConnected = true,
    sseConnected = true,
    tree,
    candidateLabel,
    candidateDigest,
    candidateSnapshot,
    candidateOpened,
    candidateHasMeshes,
    undo,
    previewDiff,
    pinned,
    ledger,
    runActive,
    stopping,
    task,
    activeTool,
    pendingApprovals,
    pendingQuestions,
    lastError,
  } = input

  const hasCandidate = Boolean(candidateSnapshot && (candidateHasMeshes || candidateOpened))
  const manualEditCount = countManualEdits(previewDiff)
  const pinnedCount = Object.keys(pinned).length

  const isStaleCandidate = Boolean(
    hasCandidate &&
      !candidateOpened &&
      candidateSnapshot &&
      ((candidateSnapshot.baseEpoch && tree?.modelEpoch && candidateSnapshot.baseEpoch !== tree.modelEpoch) ||
        (typeof candidateSnapshot.baseRevision === 'number' &&
          typeof tree?.rev === 'number' &&
          candidateSnapshot.baseRevision !== tree.rev) ||
        manualEditCount > 0),
  )

  const gate = evaluateHashAlignedGate(
    ledger,
    hasCandidate && !candidateOpened ? candidateDigest : null,
    locale,
  )

  const hasUnresolvedInterrupt = pendingApprovals.length > 0 || pendingQuestions.length > 0

  // 11-state strict priority resolution
  const transportOffline = Boolean(agentConnected && runActive && !bridgeConnected && !sseConnected)
  // A reloaded thread can carry the previous tab's HOST_OFFLINE after the new bridge is ready.
  const waitingBrowser = task?.status === 'waiting_browser' && !runActive
  const browserReady = agentConnected && bridgeConnected && engineConnected
  const error = waitingBrowser && browserReady && lastError?.kind === 'HOST_OFFLINE' ? null : lastError
  let phase: StudioPhase
  if (!engineConnected || error?.kind === 'HOST_OFFLINE' || transportOffline || (waitingBrowser && !browserReady)) {
    phase = 'offline'
  } else if (error?.kind === 'OUTCOME_UNKNOWN') {
    phase = 'error_unknown'
  } else if (error) {
    phase = 'error_recoverable'
  } else if (pendingApprovals.length > 0) {
    phase = 'approval'
  } else if (pendingQuestions.length > 0) {
    phase = 'question'
  } else if (runActive) {
    phase = 'running'
  } else if (waitingBrowser || task?.status === 'paused' || task?.status === 'suspended') {
    phase = 'paused'
  } else if (undo && (!hasCandidate || candidateOpened)) {
    phase = 'applied'
  } else if (!hasCandidate) {
    phase = 'zero'
  } else if (
    candidateSnapshot?.convergence &&
    (candidateSnapshot.convergence.grade === 'unconverged' || candidateSnapshot.convergence.grade === 'invalid')
  ) {
    phase = 'unconverged'
  } else if (isStaleCandidate) {
    phase = 'stale'
  } else if (gate.alignment === 'pending_verification') {
    phase = 'pending_gate'
  } else if (gate.hardFailures.length > 0) {
    phase = 'blocked'
  } else if (candidateSnapshot?.hasAdvLinks) {
    phase = 'advlink_copy'
  } else if (candidateSnapshot?.applyMode === 'full_model') {
    phase = 'full_model_copy'
  } else {
    phase = 'ready'
  }

  // Floating 3D Action Pill spec
  const actionPill = buildActionPill({
    phase,
    locale,
    gate,
    candidateLabel: candidateLabel ?? translate('studio.action.defaultCandidate', undefined, locale),
    activeTool,
    stopping,
    pendingApprovals,
    pendingQuestions,
    lastError,
    candidateSnapshot,
    manualEditCount,
    undo,
  })

  return {
    phase,
    gate,
    bridgeConnected,
    sseConnected,
    hasCandidate,
    isStaleCandidate,
    manualEditCount,
    pinnedCount,
    hasUnresolvedInterrupt,
    actionPill,
  }
}

function buildActionPill(args: {
  phase: StudioPhase
  locale: Locale
  gate: NormalizedGate
  candidateLabel: string
  activeTool: ActiveToolStep | null
  stopping: boolean
  pendingApprovals: PendingApproval[]
  pendingQuestions: A3Question[]
  lastError: AgentRuntimeError | null
  candidateSnapshot: CandidateSnapshot | null
  manualEditCount: number
  undo: CandidateUndo | null
}): ActionPillSpec {
  const { phase, locale, gate, candidateLabel, activeTool, stopping, pendingApprovals, pendingQuestions, lastError, candidateSnapshot, manualEditCount, undo } = args

  switch (phase) {
    case 'offline':
      return {
        visible: true,
        tone: 'danger',
        label: translate('studio.action.offlineLabel', undefined, locale),
        primaryAction: 'reconnect',
        primaryLabel: translate('studio.action.reconnect', undefined, locale),
      }
    case 'error_unknown':
      return {
        visible: true,
        tone: 'danger',
        label: translate('studio.action.outcomeUnknownLabel', undefined, locale),
        primaryAction: 'inspect_live',
        primaryLabel: translate('studio.action.inspectLive', undefined, locale),
        secondaryAction: 'focus_ai',
        secondaryLabel: translate('studio.action.viewReceipt', undefined, locale),
      }
    case 'error_recoverable':
      return {
        visible: true,
        tone: 'warning',
        label: lastError?.message ? lastError.message.slice(0, 48) : translate('studio.action.interrupted', undefined, locale),
        primaryAction: 'focus_ai',
        primaryLabel: translate('studio.action.inspect', undefined, locale),
      }
    case 'approval': {
      const firstApproval = pendingApprovals[0]
      const approvalToolLabel = firstApproval
        ? describeTool(firstApproval.tool, locale, firstApproval.args).title
        : translate('studio.action.sensitiveAction', undefined, locale)
      return {
        visible: true,
        tone: 'warning',
        label: translate(
          'studio.action.approvalLabel',
          { tool: approvalToolLabel },
          locale,
        ),
        primaryAction: 'focus_approval',
        primaryLabel: translate('studio.action.review', undefined, locale),
      }
    }
    case 'question':
      return {
        visible: true,
        tone: 'accent',
        label: pendingQuestions[0]?.question.slice(0, 44) || translate('studio.action.clarification', undefined, locale),
        primaryAction: 'focus_question',
        primaryLabel: translate('studio.action.answer', undefined, locale),
      }
    case 'paused':
      return {
        visible: true,
        tone: 'warning',
        label: translate('studio.action.pausedLabel', undefined, locale),
        primaryAction: 'resume',
        primaryLabel: translate('studio.action.resume', undefined, locale),
        secondaryAction: 'focus_ai',
        secondaryLabel: translate('studio.action.details', undefined, locale),
      }
    case 'running': {
      const toolDisplay = activeTool?.tool ? describeTool(activeTool.tool, locale, activeTool.args).title : ''
      const toolLabel = toolDisplay
        ? activeTool?.solver?.caseIndex
          ? `${toolDisplay} · ${activeTool.solver.caseIndex}/${activeTool.solver.caseCount ?? '?'}`
          : toolDisplay
        : translate('studio.action.agentRunning', undefined, locale)
      return {
        visible: true,
        tone: 'accent',
        label: stopping ? translate('studio.action.stopping', undefined, locale) : toolLabel,
        primaryAction: 'stop',
        primaryLabel: translate('studio.action.stop', undefined, locale),
      }
    }
    case 'applied':
      return {
        visible: Boolean(undo),
        tone: 'success',
        label: translate('studio.action.appliedLabel', undefined, locale),
        primaryAction: 'undo',
        primaryLabel: translate('studio.action.undoApply', undefined, locale),
      }
    case 'unconverged': {
      const res = candidateSnapshot?.convergence?.max_log10_residual
      const suffix = typeof res === 'number' ? ` (log10=${res.toFixed(2)})` : ''
      return {
        visible: true,
        tone: 'danger',
        label: translate('studio.action.unconvergedLabel', { label: candidateLabel, suffix }, locale),
        showCompareToggle: true,
        primaryAction: 'save_copy',
        primaryLabel: translate('studio.action.saveCopy', undefined, locale),
        secondaryAction: 'open_constraints',
        secondaryLabel: translate('studio.action.residuals', undefined, locale),
      }
    }
    case 'stale':
      return {
        visible: true,
        tone: 'warning',
        label: translate('studio.action.staleLabel', { label: candidateLabel, count: manualEditCount }, locale),
        showCompareToggle: true,
        primaryAction: 'recompute',
        primaryLabel: translate('studio.action.recompute', undefined, locale),
        secondaryAction: 'save_copy',
        secondaryLabel: translate('studio.action.saveCopy', undefined, locale),
      }
    case 'pending_gate':
      return {
        visible: true,
        tone: 'warning',
        label: translate('studio.action.gatePendingLabel', { label: candidateLabel }, locale),
        showCompareToggle: true,
        primaryAction: 'save_and_open',
        primaryLabel: translate('studio.action.saveAndOpen', undefined, locale),
        secondaryAction: 'open_constraints',
        secondaryLabel: translate('studio.action.constraints', undefined, locale),
      }
    case 'blocked':
      return {
        visible: true,
        tone: 'danger',
        label: `${candidateLabel} · ${gate.primaryReason || translate('studio.action.constraintFailed', undefined, locale)}`,
        showCompareToggle: true,
        primaryAction: 'open_constraints',
        primaryLabel: translate('studio.action.inspectBlocked', undefined, locale),
        secondaryAction: 'save_copy',
        secondaryLabel: translate('studio.action.saveCopyAnyway', undefined, locale),
      }
    case 'advlink_copy':
      return {
        visible: true,
        tone: 'accent',
        label: translate('studio.action.advlinkLabel', { label: candidateLabel }, locale),
        showCompareToggle: true,
        primaryAction: 'save_and_open',
        primaryLabel: translate('studio.action.saveAndOpen', undefined, locale),
        secondaryAction: 'clear_candidate',
        secondaryLabel: translate('studio.action.dismissPreview', undefined, locale),
      }
    case 'full_model_copy':
      return {
        visible: true,
        tone: 'accent',
        label: translate('studio.action.fullModelLabel', { label: candidateLabel }, locale),
        showCompareToggle: true,
        primaryAction: 'save_and_open',
        primaryLabel: translate('studio.action.saveAndOpen', undefined, locale),
        secondaryAction: 'save_copy',
        secondaryLabel: translate('studio.action.saveCopyOnly', undefined, locale),
      }
    case 'ready':
      return {
        visible: true,
        tone: 'accent',
        label: candidateLabel,
        showCompareToggle: true,
        primaryAction: 'apply',
        primaryLabel: translate('studio.action.applyToModel', undefined, locale),
        secondaryAction: 'save_copy',
        secondaryLabel: translate('studio.action.saveCopy', undefined, locale),
      }
    case 'zero':
    default:
      return { visible: false, tone: 'neutral', label: '' }
  }
}
