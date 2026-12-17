/**
 * Actionable Runtime Cards inside AI Copilot:
 * Renders ONLY active actionable cards (Offline, OUTCOME_UNKNOWN, Recoverable error,
 * Approval with Contract B reason, Pending Question, Paused task, and SSOT Candidate Diff).
 * Live running progress & tool telemetry now live natively in TurnProcessTimeline + LiveTurnTail.
 *
 * CONTRACT: Never use <textarea> inside agent-drawer here — [data-testid="agent-drawer"] textarea
 * MUST uniquely match <Composer /> for golden E2E compatibility.
 */
import { useState } from 'react'
import { useCandidateView } from '../../agent/candidateView'
import { reconnectAgentBridge } from '../../agent/bridge'
import { useAgent } from '../../agent/store'
import { Button } from '../../design-system/primitives'
import { useAgentStore } from '../../domain/agent/agentStore'
import { describeTool } from '../../domain/projection/projectConversationTurns'
import type { StudioSnapshot } from '../../domain/projection/selectStudioState'
import { useLocale, useT, type I18nKey } from '../../i18n'
import { previewProjectCandidate } from '../../kernel/transport/candidateArtifacts'
import { useLayoutStore } from '../../shell/layoutStore'
import { useStore } from '../../store'
import { approvalCandidateInfo } from './approvalCandidate'

const CONVERGENCE_KEYS: Record<string, I18nKey> = {
  standard: 'conv.standard',
  exploratory: 'conv.exploratory',
  unconverged: 'conv.unconverged',
  invalid: 'conv.invalid',
}

export function RuntimeCards({ snapshot }: { snapshot: StudioSnapshot }) {
  const t = useT()
  const locale = useLocale((s) => s.locale)
  const pendingApprovals = useAgentStore((s) => s.pendingApprovals)
  const events = useAgentStore((s) => s.events)
  const pendingQuestions = useAgentStore((s) => s.pendingQuestions)
  const decideApproval = useAgentStore((s) => s.decideApproval)
  const answerQuestion = useAgentStore((s) => s.answerQuestion)
  const resumeRun = useAgentStore((s) => s.resumeRun)
  const stopRun = useAgentStore((s) => s.stopRun)
  const stopping = useAgentStore((s) => s.stopping)
  const task = useAgentStore((s) => s.task)
  const lastError = useAgentStore((s) => s.lastError)
  const clearError = useAgentStore((s) => s.clearError)
  const reconnectStream = useAgentStore((s) => s.reconnectStream)
  const connectAgent = useAgent((s) => s.connect)
  const projectId = useAgent((s) => s.projectId)
  const loadTree = useStore((s) => s.loadTree)

  const candLabel = useCandidateView((s) => s.label)
  const candSnapshot = useCandidateView((s) => s.snapshot)
  const candOpened = useCandidateView((s) => s.opened)
  const focusGeom = useCandidateView((s) => s.focusGeom)
  const setDeckOpen = useLayoutStore((s) => s.setDeckOpen)

  const [previewingRef, setPreviewingRef] = useState<string | null>(null)
  const [rejectDraft, setRejectDraft] = useState<{ approvalId: string | null; text: string }>({
    approvalId: null,
    text: '',
  })
  const [questionDraft, setQuestionDraft] = useState<{
    questionId: string | null
    selected: string[]
    custom: string
  }>({ questionId: null, selected: [], custom: '' })

  const approval = pendingApprovals[0]
  const activeApprovalId = approval?.id ?? null
  const rejectReason = rejectDraft.approvalId === activeApprovalId ? rejectDraft.text : ''
  const setRejectReason = (text: string) => setRejectDraft({ approvalId: activeApprovalId, text })
  const question = pendingQuestions[0]
  const activeQuestionId = question?.question_id ?? null
  const selectedOpts = questionDraft.questionId === activeQuestionId ? questionDraft.selected : []
  const customAnswer = questionDraft.questionId === activeQuestionId ? questionDraft.custom : ''

  const setSelectedOpts = (updater: string[] | ((cur: string[]) => string[])) => {
    setQuestionDraft((prev) => {
      const base = prev.questionId === activeQuestionId ? prev.selected : []
      const next = typeof updater === 'function' ? updater(base) : updater
      const custom = prev.questionId === activeQuestionId ? prev.custom : ''
      return { questionId: activeQuestionId, selected: next, custom }
    })
  }
  const setCustomAnswer = (custom: string) => {
    setQuestionDraft((prev) => ({
      questionId: activeQuestionId,
      selected: prev.questionId === activeQuestionId ? prev.selected : [],
      custom,
    }))
  }

  return (
    <>
      {/* 1. Offline card */}
      {snapshot.phase === 'offline' && (
        <div className="rt-card tone-danger" data-testid="card-offline">
          <div className="rt-card-head">
            <span className="rt-card-title">{t('card.offline.title')}</span>
          </div>
          <div className="rt-card-body">
            {t('card.offline.body')}
          </div>
          <div className="rt-card-actions">
            <Button
              variant="soft-danger"
              size="xs"
              onClick={() => {
                clearError()
                reconnectAgentBridge()
                void connectAgent()
                reconnectStream()
                void loadTree().catch(() => {})
              }}
            >
              {t('card.offline.reconnect')}
            </Button>
          </div>
        </div>
      )}

      {/* 2. OUTCOME_UNKNOWN safety card (never offers blind 1-click retry) */}
      {lastError?.kind === 'OUTCOME_UNKNOWN' && (
        <div className="rt-card tone-danger" data-testid="card-outcome-unknown">
          <div className="rt-card-head">
            <span className="rt-card-title">{t('card.outcomeUnknown.title')}</span>
            <span className="rt-card-meta">OUTCOME_UNKNOWN</span>
          </div>
          <div className="rt-card-body">
            {t('card.outcomeUnknown.body')}
            {lastError.message ? <div className="rt-card-meta">{lastError.message}</div> : null}
          </div>
          <div className="rt-card-actions">
            <Button
              variant="soft-danger"
              size="xs"
              onClick={() => {
                void loadTree()
                clearError()
              }}
            >
              {t('card.outcomeUnknown.inspect')}
            </Button>
          </div>
        </div>
      )}

      {/* 3. Recoverable error card */}
      {lastError && lastError.kind !== 'OUTCOME_UNKNOWN' && snapshot.phase !== 'offline' && (
        <div className="rt-card tone-warning" data-testid="card-error">
          <div className="rt-card-head">
            <span className="rt-card-title">{t('card.error.title')}</span>
            {lastError.code && <span className="rt-card-meta">{lastError.code}</span>}
          </div>
          <div className="rt-card-body">{lastError.message}</div>
          <div className="rt-card-actions">
            <Button variant="ghost" size="xs" onClick={clearError}>
              {t('card.error.dismiss')}
            </Button>
            {pendingApprovals.length > 0 || pendingQuestions.length > 0 ? (
              <Button
                variant="soft-danger"
                size="xs"
                disabled={stopping}
                onClick={() => {
                  clearError()
                  void stopRun('stop')
                }}
              >
                {t('studio.action.stop')}
              </Button>
            ) : snapshot.phase === 'error_recoverable' ? (
              <Button variant="soft-warn" size="xs" onClick={() => void resumeRun()}>
                {t('card.error.resume')}
              </Button>
            ) : null}
          </div>
        </div>
      )}

      {/* 4. Approval card (Contract B: optional reason, both Approve & Reject resume into running) */}
      {approval && (() => {
        const rawConflicts = Array.isArray(approval.args?.pinned_conflicts)
          ? (approval.args.pinned_conflicts as Record<string, unknown>[])
          : []
        const isPinned = rawConflicts.length > 0
        const isApplyLive = approval.tool === 'fs_write' && approval.args?.action === 'apply_live'
        const savePath = !isPinned && approval.tool === 'fs_write' && approval.args?.action === 'save_candidate'
          && typeof approval.args.path === 'string' ? approval.args.path : ''
        const overwrite = Boolean(savePath && approval.args?.overwrite)
        const candidateRef = typeof approval.args?.candidate_ref === 'string' ? approval.args.candidate_ref : null
        const candidateMatchesPreview = Boolean(candidateRef && candSnapshot?.candidate_ref === candidateRef)
        const recordedCandidate = approvalCandidateInfo(events, candidateRef)
        const hasHumanCandidateName = typeof candLabel === 'string'
          && candLabel.trim().length > 0
          && !/^(?:[0-9a-f]{32}|[0-9a-f-]{36})$/i.test(candLabel.trim())
        const previewCandidateName = candidateMatchesPreview && hasHumanCandidateName ? candLabel : null
        const candidateName = previewCandidateName
          ?? recordedCandidate?.label
          ?? (isApplyLive ? t('card.approval.applyLive.candidateFallback') : null)
        const candidateDiff = candidateMatchesPreview ? (candSnapshot?.parmDiff ?? []) : []
        const applyMode = candidateMatchesPreview ? candSnapshot?.applyMode : recordedCandidate?.applyMode
        const changedGeometryCount = new Set(candidateDiff.map((row) => row.geom_id)).size
        const toolMetaLabel = isApplyLive
          ? t('card.approval.applyLive.label')
          : describeTool(approval.tool, locale, approval.args).title
        const argsPreview = !isPinned && !isApplyLive && !savePath && approval.args && Object.keys(approval.args).length > 0
          ? (() => {
              const a = approval.args
              if (approval.tool === 'fs_write') {
                const lines: string[] = []
                if (typeof a.path === 'string') lines.push(`path: ${a.path}`)
                if (typeof a.new_path === 'string') lines.push(`new_path: ${a.new_path}`)
                if (typeof a.overwrite === 'boolean') lines.push(`overwrite: ${String(a.overwrite)}`)
                if (typeof a.line_start === 'number' && typeof a.line_end === 'number') {
                  lines.push(`lines: L${a.line_start}–L${a.line_end}`)
                }
                if (typeof a.text === 'string') {
                  const preview = a.text.length > 260 ? `${a.text.slice(0, 260)}…` : a.text
                  lines.push(`text (${a.text.length} chars):\n${preview}`)
                }
                if (lines.length) return lines.join('\n')
              }
              try {
                const raw = JSON.stringify(a, (key, value) =>
                  /(?:^|_)(?:id|ref)$/i.test(key) ? undefined : value,
                  2,
                )
                return raw.length > 600 ? `${raw.slice(0, 600)}…` : raw
              } catch {
                return ''
              }
            })()
          : ''
        return (
          <div className="rt-card tone-warning" data-testid="card-approval">
            <div className="rt-card-head">
              <span className="rt-card-title" style={{ overflowWrap: 'anywhere' }}>
                {isPinned
                  ? t('card.approval.pinnedTitle')
                  : isApplyLive
                    ? t(
                        applyMode === 'full_model'
                          ? 'card.approval.applyLive.fullTitle'
                          : 'card.approval.applyLive.title',
                      )
                    : savePath
                      ? t(overwrite ? 'card.approval.save.overwriteTitle' : 'card.approval.save.title', { path: savePath })
                      : t('card.approval.title')}
              </span>
              {!isApplyLive && !savePath && <span className="rt-card-meta">{toolMetaLabel}</span>}
            </div>
            {savePath ? (
              candidateName ? <div className="rt-card-body">{t('card.approval.applyLive.candidate', { name: candidateName })}</div> : null
            ) : isApplyLive ? (
              <>
                {candidateName && <div className="rt-card-body">{t('card.approval.applyLive.candidate', { name: candidateName })}</div>}
                {candidateDiff.length > 0 && (
                  <div className="rt-card-body">
                    {t('card.approval.applyLive.changes', {
                      parameters: candidateDiff.length,
                      components: changedGeometryCount,
                    })}
                  </div>
                )}
              </>
            ) : approval.reason ? <div className="rt-card-body">{approval.reason}</div> : null}
            {argsPreview && (
              <pre
                className="rt-card-meta"
                style={{ maxHeight: 140, overflow: 'auto', whiteSpace: 'pre-wrap', wordBreak: 'break-word', margin: '4px 0 6px' }}
              >
                {argsPreview}
              </pre>
            )}
            {isPinned && (
              <table className="rt-pin-table" data-testid="card-approval-pinned-table">
                <thead>
                  <tr>
                    <th>{t('card.approval.pinnedColParm')}</th>
                    <th>{t('card.approval.pinnedColLocked')}</th>
                    <th>{t('card.approval.pinnedColProposed')}</th>
                  </tr>
                </thead>
                <tbody>
                  {rawConflicts.slice(0, 8).map((c, idx) => {
                    const gName = String(c.geom_name ?? c.geom_id ?? '')
                    const grp = c.group ? `.${String(c.group)}` : ''
                    const parm = String(c.parm ?? '')
                    const unit = c.unit ? ` ${String(c.unit)}` : ''
                    const proposedText =
                      typeof c.proposed_value === 'number'
                        ? `${c.proposed_value}${unit}`
                        : c.proposed_value === 'DELETED_OR_REPLACED'
                          ? t('card.approval.pinnedDeletedOrReplaced')
                          : String(c.proposed_value ?? '')
                    return (
                      <tr key={`${gName}:${grp}:${parm}:${idx}`}>
                        <td>{`${gName}${grp}.${parm}`}</td>
                        <td>{`${String(c.locked_value ?? '')}${unit}`}</td>
                        <td className="is-proposed">{proposedText}</td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            )}
            <input
              className="rt-card-input"
              value={rejectReason}
              onChange={(e) => setRejectReason(e.target.value)}
              placeholder={t('card.approval.reasonPlaceholder')}
            />
            <div className="rt-card-actions">
              {(isApplyLive || Boolean(savePath)) && candidateRef && !candidateMatchesPreview && projectId && (
                <Button
                  variant="ghost"
                  size="xs"
                  disabled={previewingRef === candidateRef}
                  onClick={() => {
                    setPreviewingRef(candidateRef)
                    void previewProjectCandidate(projectId, candidateRef)
                      .catch(() => {})
                      .finally(() => setPreviewingRef((cur) => (cur === candidateRef ? null : cur)))
                  }}
                >
                  {t('card.approval.preview3d')}
                </Button>
              )}
              <Button
                variant="soft-danger"
                size="xs"
                onClick={() => {
                  const r = rejectReason
                  setRejectReason('')
                  void decideApproval(approval.id, false, 'once', r)
                }}
              >
                {t('card.approval.reject')}
              </Button>
              {!isPinned && (
                <Button
                  variant="ghost"
                  size="xs"
                  onClick={() => {
                    setRejectReason('')
                    void decideApproval(approval.id, true, 'thread')
                  }}
                >
                  {t('card.approval.approveThread')}
                </Button>
              )}
              <Button
                variant="primary"
                size="xs"
                onClick={() => {
                  setRejectReason('')
                  void decideApproval(approval.id, true, 'once')
                }}
              >
                {t(isApplyLive ? 'card.approval.applyLive.approve' : overwrite ? 'card.approval.save.overwrite'
                  : savePath ? 'card.approval.save.approve' : 'card.approval.approve')}
              </Button>
            </div>
          </div>
        )
      })()}

      {/* 5. Active Clarification Question card (turns into inline prose record once submitted) */}
      {question && (
        <div className="rt-card tone-accent" data-testid="card-question">
          <div className="rt-card-head">
            <span className="rt-card-title">{t('card.question.title')}</span>
            {question.unit && <span className="rt-card-meta">{question.unit}</span>}
          </div>
          <div className="rt-card-body">{question.question}</div>
          {question.options.length > 0 && (
            <div className="rt-options">
              {question.options.map((opt) => {
                const picked = selectedOpts.includes(opt.id)
                return (
                  <button
                    key={opt.id}
                    type="button"
                    className={`rt-option${picked ? ' is-selected' : ''}`}
                    onClick={() => {
                      if (question.multi_select) {
                        setSelectedOpts((cur) =>
                          cur.includes(opt.id) ? cur.filter((x) => x !== opt.id) : [...cur, opt.id],
                        )
                      } else {
                        setSelectedOpts([opt.id])
                      }
                    }}
                  >
                    <div>
                      <strong>{opt.label}</strong>
                      {opt.recommended ? ` · ${t('card.question.recommended')}` : ''}
                    </div>
                    {opt.description && <div className="rt-card-meta">{opt.description}</div>}
                  </button>
                )
              })}
            </div>
          )}
          {question.allow_custom && (
            <input
              className="rt-card-input"
              value={customAnswer}
              onChange={(e) => setCustomAnswer(e.target.value)}
              placeholder={t('card.question.customPlaceholder')}
            />
          )}
          <div className="rt-card-actions">
            <Button
              variant="primary"
              size="xs"
              disabled={!selectedOpts.length && !customAnswer.trim()}
              onClick={() => {
                const payload = { selected: selectedOpts, custom: customAnswer.trim() || undefined }
                setSelectedOpts([])
                setCustomAnswer('')
                void answerQuestion(question.question_id, payload)
              }}
            >
              {t('card.question.submit')}
            </Button>
          </div>
        </div>
      )}

      {/* 6. Paused task / budget card */}
      {snapshot.phase === 'paused' && (
        <div className="rt-card tone-warning" data-testid="card-paused">
          <div className="rt-card-head">
            <span className="rt-card-title">{t('card.paused.title')}</span>
            {task?.budget && (
              <span className="rt-card-meta">
                {task.budget.analysis_used}/{task.budget.analysis_limit} {t('card.paused.solves')}
              </span>
            )}
          </div>
          <div className="rt-card-body">
            {task?.objective || t('card.paused.fallbackBody')}
          </div>
          <div className="rt-card-actions">
            <Button variant="primary" size="xs" onClick={() => void resumeRun()}>
              {t('card.paused.resume')}
            </Button>
          </div>
        </div>
      )}

      {/* 7. Active SSOT Candidate Diff Card (when a candidate is in preview) */}
      {candSnapshot && !candOpened && snapshot.hasCandidate && (
        <div
          className={`rt-card cand-diff-card${
            snapshot.phase === 'unconverged' || snapshot.phase === 'blocked'
              ? ' tone-danger'
              : snapshot.phase === 'stale' || snapshot.phase === 'pending_gate'
                ? ' tone-warning'
                : ''
          }`}
          data-testid="card-candidate-diff"
        >
          <div className="rt-card-head">
            <span className="rt-card-title">{candLabel || t('card.candidate.defaultTitle')}</span>
            <span className="rt-card-meta">
              {candSnapshot.candidate_ref ?? candSnapshot.snapshot_sha256.slice(0, 8)}
            </span>
          </div>

          {candSnapshot.convergence && (
            <div className="rt-card-meta">
              {t('card.candidate.convergence')}:{' '}
              {CONVERGENCE_KEYS[candSnapshot.convergence.grade]
                ? t(CONVERGENCE_KEYS[candSnapshot.convergence.grade])
                : candSnapshot.convergence.grade}
              {typeof candSnapshot.convergence.max_log10_residual === 'number'
                ? ` (log10=${candSnapshot.convergence.max_log10_residual.toFixed(2)})`
                : ''}
            </div>
          )}

          {candSnapshot.parmDiff && candSnapshot.parmDiff.length > 0 && (
            <div className="cand-diff-list">
              {candSnapshot.parmDiff.map((row, idx) => (
                <div
                  key={`${row.geom_id}:${row.parm}:${idx}`}
                  className="cand-diff-row"
                  title={t('card.candidate.focusTooltip')}
                  onClick={() => {
                    if (row.geom_id) focusGeom(row.geom_id)
                  }}
                >
                  <span>
                    {row.geom_name || row.geom_id}.{row.parm}
                    {row.source === 'link_cascade' && (
                      <span className="cand-badge-cascade">{t('card.candidate.cascadeBadge')}{row.link ? ` · ${row.link}` : ''}</span>
                    )}
                    {row.source === 'unknown' && <span> · {t('card.candidate.sourceUnknown')}</span>}
                  </span>
                  <span className="cand-diff-vals" title={`${row.old} → ${row.val}`}>
                    {Number(row.old.toPrecision(8))} → {Number(row.val.toPrecision(8))}
                    {row.unit === 'native' ? ` ${t('card.candidate.nativeUnits')}` : row.unit ? ` ${row.unit}` : ''}
                  </span>
                </div>
              ))}
            </div>
          )}

          <div className="rt-card-actions">
            <Button variant="ghost" size="xs" onClick={() => setDeckOpen(true, 'aero')}>
              {t('card.candidate.openConstraints')}
            </Button>
          </div>
        </div>
      )}
    </>
  )
}
