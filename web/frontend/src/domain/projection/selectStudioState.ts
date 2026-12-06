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
  detail?: string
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
  secondaryAction?: 'save_copy' | 'save_and_open' | 'clear_candidate' | 'open_constraints' | 'apply_anyway' | 'focus_ai'
  secondaryLabel?: string
  showCompareToggle?: boolean
}

export interface StudioProjectionInput {
  zh: boolean
  engineConnected: boolean
  agentConnected: boolean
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
  hasCandidate: boolean
  isStaleCandidate: boolean
  manualEditCount: number
  pinnedCount: number
  hasUnresolvedInterrupt: boolean
  topbarConstraintPill: {
    tone: ActionPillTone
    text: string
  }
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
    zh,
    engineConnected,
    agentConnected,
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
    zh,
  )

  const hasUnresolvedInterrupt = pendingApprovals.length > 0 || pendingQuestions.length > 0

  // 11-state strict priority resolution
  let phase: StudioPhase
  if (!engineConnected || lastError?.kind === 'HOST_OFFLINE') {
    phase = 'offline'
  } else if (lastError?.kind === 'OUTCOME_UNKNOWN') {
    phase = 'error_unknown'
  } else if (lastError) {
    phase = 'error_recoverable'
  } else if (pendingApprovals.length > 0) {
    phase = 'approval'
  } else if (pendingQuestions.length > 0) {
    phase = 'question'
  } else if (task?.status === 'paused' || task?.status === 'suspended') {
    phase = 'paused'
  } else if (runActive) {
    phase = 'running'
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

  // Topbar SSOT constraint badge
  const topbarConstraintPill = buildTopbarPill(phase, gate, agentConnected, zh)

  // Floating 3D Action Pill spec
  const actionPill = buildActionPill({
    phase,
    zh,
    gate,
    candidateLabel: candidateLabel ?? (zh ? '候选方案' : 'Candidate'),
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
    hasCandidate,
    isStaleCandidate,
    manualEditCount,
    pinnedCount,
    hasUnresolvedInterrupt,
    topbarConstraintPill,
    actionPill,
  }
}

function buildTopbarPill(
  phase: StudioPhase,
  gate: NormalizedGate,
  agentConnected: boolean,
  zh: boolean,
): StudioSnapshot['topbarConstraintPill'] {
  if (phase === 'offline') {
    return { tone: 'danger', text: zh ? '引擎离线' : 'Engine Offline' }
  }
  if (!agentConnected) {
    return { tone: 'neutral', text: zh ? '单机 CAD' : 'Local CAD' }
  }
  if (phase === 'approval') {
    return { tone: 'warning', text: zh ? '待审批' : 'Approval' }
  }
  if (phase === 'question') {
    return { tone: 'accent', text: zh ? '待确认' : 'Question' }
  }
  if (phase === 'running') {
    return { tone: 'accent', text: zh ? '求解中' : 'Running' }
  }
  if (phase === 'unconverged') {
    return { tone: 'danger', text: zh ? '未收敛' : 'Unconverged' }
  }
  if (gate.alignment === 'pending_verification') {
    return { tone: 'warning', text: zh ? '门禁待复核' : 'Gate Pending' }
  }
  if (gate.hardFailures.length > 0) {
    return {
      tone: 'danger',
      text: gate.primaryReason || (zh ? `${gate.hardFailures.length} 项超限` : `${gate.hardFailures.length} failed`),
    }
  }
  if (gate.totalSpecs > 0) {
    return {
      tone: gate.staleOrUnverifiedCount > 0 ? 'warning' : 'success',
      text: `${gate.passedSpecs}/${gate.totalSpecs} ${zh ? '约束' : 'Specs'}`,
    }
  }
  return { tone: 'neutral', text: zh ? '约束未设' : 'No Specs' }
}

function buildActionPill(args: {
  phase: StudioPhase
  zh: boolean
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
  const { phase, zh, gate, candidateLabel, activeTool, stopping, pendingApprovals, pendingQuestions, lastError, candidateSnapshot, manualEditCount, undo } = args

  switch (phase) {
    case 'offline':
      return {
        visible: true,
        tone: 'danger',
        label: zh ? '引擎或主机已断开' : 'Engine / Host disconnected',
        primaryAction: 'reconnect',
        primaryLabel: zh ? '重新连接' : 'Reconnect',
      }
    case 'error_unknown':
      return {
        visible: true,
        tone: 'danger',
        label: zh ? '写入结果待确认（禁止盲目重试）' : 'Write outcome uncertain (verify first)',
        primaryAction: 'inspect_live',
        primaryLabel: zh ? '检查实时模型' : 'Inspect Live Model',
        secondaryAction: 'focus_ai',
        secondaryLabel: zh ? '查看回执' : 'View Receipt',
      }
    case 'error_recoverable':
      return {
        visible: true,
        tone: 'warning',
        label: lastError?.message ? lastError.message.slice(0, 48) : (zh ? '执行中断' : 'Execution interrupted'),
        primaryAction: 'focus_ai',
        primaryLabel: zh ? '前往处理' : 'Inspect',
      }
    case 'approval':
      return {
        visible: true,
        tone: 'warning',
        label: zh
          ? `等待审批：${pendingApprovals[0]?.tool ?? '敏感操作'}`
          : `Approval needed: ${pendingApprovals[0]?.tool ?? 'action'}`,
        primaryAction: 'focus_approval',
        primaryLabel: zh ? '前往审批' : 'Review',
      }
    case 'question':
      return {
        visible: true,
        tone: 'accent',
        label: pendingQuestions[0]?.question.slice(0, 44) || (zh ? 'AI 需要确认设计参数' : 'Clarification needed'),
        primaryAction: 'focus_question',
        primaryLabel: zh ? '回复确认' : 'Answer',
      }
    case 'paused':
      return {
        visible: true,
        tone: 'warning',
        label: zh ? '任务已暂停（等待继续或调整预算）' : 'Task paused',
        primaryAction: 'resume',
        primaryLabel: zh ? '继续执行' : 'Resume',
        secondaryAction: 'focus_ai',
        secondaryLabel: zh ? '查看进度' : 'Details',
      }
    case 'running': {
      const toolLabel = activeTool?.tool
        ? activeTool.solver?.caseIndex
          ? `${activeTool.tool} · ${activeTool.solver.caseIndex}/${activeTool.solver.caseCount ?? '?'}`
          : activeTool.tool
        : zh
          ? 'AI 推演与求解中'
          : 'Agent running'
      return {
        visible: true,
        tone: 'accent',
        label: stopping ? (zh ? '正在安全停止…' : 'Stopping…') : toolLabel,
        primaryAction: 'stop',
        primaryLabel: zh ? '停止' : 'Stop',
      }
    }
    case 'applied':
      return {
        visible: Boolean(undo),
        tone: 'success',
        label: zh ? '候选已应用到实时模型' : 'Candidate applied to live model',
        primaryAction: 'undo',
        primaryLabel: zh ? '撤销应用' : 'Undo Apply',
      }
    case 'unconverged': {
      const res = candidateSnapshot?.convergence?.max_log10_residual
      const suffix = typeof res === 'number' ? ` (log10=${res.toFixed(2)})` : ''
      return {
        visible: true,
        tone: 'danger',
        label: zh ? `${candidateLabel} · 求解未收敛${suffix}` : `${candidateLabel} · Unconverged${suffix}`,
        showCompareToggle: true,
        primaryAction: 'save_copy',
        primaryLabel: zh ? '另存副本' : 'Save Copy',
        secondaryAction: 'open_constraints',
        secondaryLabel: zh ? '查看残差' : 'Residuals',
      }
    }
    case 'stale':
      return {
        visible: true,
        tone: 'warning',
        label: zh
          ? `${candidateLabel} · 基线已手改 (${manualEditCount})，需重算`
          : `${candidateLabel} · Baseline edited (${manualEditCount}), stale`,
        showCompareToggle: true,
        primaryAction: 'recompute',
        primaryLabel: zh ? '基于手改重算' : 'Recompute',
        secondaryAction: 'save_copy',
        secondaryLabel: zh ? '另存副本' : 'Save Copy',
      }
    case 'pending_gate':
      return {
        visible: true,
        tone: 'warning',
        label: zh ? `${candidateLabel} · 门禁待复核` : `${candidateLabel} · Gate pending`,
        showCompareToggle: true,
        primaryAction: 'save_and_open',
        primaryLabel: zh ? '另存并打开副本' : 'Save & Open Copy',
        secondaryAction: 'open_constraints',
        secondaryLabel: zh ? '查看约束' : 'Constraints',
      }
    case 'blocked':
      return {
        visible: true,
        tone: 'danger',
        label: `${candidateLabel} · ${gate.primaryReason || (zh ? '存在超限项' : 'Constraint failed')}`,
        showCompareToggle: true,
        primaryAction: 'open_constraints',
        primaryLabel: zh ? '查看超限' : 'Inspect',
        secondaryAction: 'save_copy',
        secondaryLabel: zh ? '仍另存副本' : 'Save Copy',
      }
    case 'advlink_copy':
      return {
        visible: true,
        tone: 'accent',
        label: zh
          ? `${candidateLabel} · 含原生 AdvLink 联动`
          : `${candidateLabel} · Native AdvLink model`,
        showCompareToggle: true,
        primaryAction: 'save_and_open',
        primaryLabel: zh ? '另存并打开副本' : 'Save & Open Copy',
        secondaryAction: 'clear_candidate',
        secondaryLabel: zh ? '收起预览' : 'Dismiss',
      }
    case 'full_model_copy':
      return {
        visible: true,
        tone: 'accent',
        label: zh
          ? `${candidateLabel} · 独立整机候选`
          : `${candidateLabel} · Full-model candidate`,
        showCompareToggle: true,
        primaryAction: 'save_and_open',
        primaryLabel: zh ? '另存并打开副本' : 'Save & Open Copy',
        secondaryAction: 'save_copy',
        secondaryLabel: zh ? '仅另存副本' : 'Save Copy Only',
      }
    case 'ready':
      return {
        visible: true,
        tone: 'accent',
        label: candidateLabel,
        showCompareToggle: true,
        primaryAction: 'apply',
        primaryLabel: zh ? '应用到模型' : 'Apply to Model',
        secondaryAction: 'save_copy',
        secondaryLabel: zh ? '另存副本' : 'Save Copy',
      }
    case 'zero':
    default:
      return { visible: false, tone: 'neutral', label: '' }
  }
}
