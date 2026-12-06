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
import { useAgent } from '../../agent/store'
import { Button } from '../../design-system/primitives'
import { useAgentStore } from '../../domain/agent/agentStore'
import type { StudioSnapshot } from '../../domain/projection/selectStudioState'
import { useLocale } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'
import { useStore } from '../../store'

const CONVERGENCE_ZH: Record<string, string> = {
  standard: '标准收敛',
  exploratory: '探索级收敛',
  unconverged: '未收敛',
  invalid: '无效物理值',
}

const CONVERGENCE_EN: Record<string, string> = {
  standard: 'Standard',
  exploratory: 'Exploratory',
  unconverged: 'Unconverged',
  invalid: 'Invalid',
}

export function RuntimeCards({ snapshot }: { snapshot: StudioSnapshot }) {
  const zh = useLocale((s) => s.locale === 'zh')
  const pendingApprovals = useAgentStore((s) => s.pendingApprovals)
  const pendingQuestions = useAgentStore((s) => s.pendingQuestions)
  const decideApproval = useAgentStore((s) => s.decideApproval)
  const answerQuestion = useAgentStore((s) => s.answerQuestion)
  const resumeRun = useAgentStore((s) => s.resumeRun)
  const task = useAgentStore((s) => s.task)
  const lastError = useAgentStore((s) => s.lastError)
  const clearError = useAgentStore((s) => s.clearError)
  const reconnectStream = useAgentStore((s) => s.reconnectStream)
  const connectAgent = useAgent((s) => s.connect)
  const loadTree = useStore((s) => s.loadTree)

  const candLabel = useCandidateView((s) => s.label)
  const candSnapshot = useCandidateView((s) => s.snapshot)
  const candOpened = useCandidateView((s) => s.opened)
  const focusGeom = useCandidateView((s) => s.focusGeom)
  const setDeckOpen = useLayoutStore((s) => s.setDeckOpen)

  const [rejectReason, setRejectReason] = useState('')
  const [selectedOpts, setSelectedOpts] = useState<string[]>([])
  const [customAnswer, setCustomAnswer] = useState('')

  const l = (cn: string, en: string) => (zh ? cn : en)
  const approval = pendingApprovals[0]
  const question = pendingQuestions[0]

  return (
    <>
      {/* 1. Offline card */}
      {snapshot.phase === 'offline' && (
        <div className="rt-card tone-danger" data-testid="card-offline">
          <div className="rt-card-head">
            <span className="rt-card-title">{l('主机或引擎已断开', 'Engine / Host disconnected')}</span>
          </div>
          <div className="rt-card-body">
            {l(
              '已完成的制品仍保留在工作区。重新连接后可继续当前会话。',
              'Completed artifacts remain preserved. Reconnect to resume.',
            )}
          </div>
          <div className="rt-card-actions">
            <Button
              variant="soft-danger"
              size="xs"
              onClick={() => {
                void connectAgent()
                reconnectStream()
                void loadTree().catch(() => {})
              }}
            >
              {l('重新连接', 'Reconnect')}
            </Button>
          </div>
        </div>
      )}

      {/* 2. OUTCOME_UNKNOWN safety card (never offers blind 1-click retry) */}
      {lastError?.kind === 'OUTCOME_UNKNOWN' && (
        <div className="rt-card tone-danger" data-testid="card-outcome-unknown">
          <div className="rt-card-head">
            <span className="rt-card-title">{l('写入结果待确认', 'Write outcome uncertain')}</span>
            <span className="rt-card-meta">OUTCOME_UNKNOWN</span>
          </div>
          <div className="rt-card-body">
            {l(
              '实时模型写入回执未确认。请先刷新并核对实时模型几何状态，切勿盲目重试。',
              'Live write receipt was not confirmed. Refresh and inspect the live model before taking any further action.',
            )}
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
              {l('刷新并核对实时模型', 'Inspect Live Model')}
            </Button>
          </div>
        </div>
      )}

      {/* 3. Recoverable error card */}
      {lastError && lastError.kind !== 'OUTCOME_UNKNOWN' && snapshot.phase !== 'offline' && (
        <div className="rt-card tone-warning" data-testid="card-error">
          <div className="rt-card-head">
            <span className="rt-card-title">{l('执行中断', 'Execution interrupted')}</span>
            {lastError.code && <span className="rt-card-meta">{lastError.code}</span>}
          </div>
          <div className="rt-card-body">{lastError.message}</div>
          <div className="rt-card-actions">
            <Button variant="ghost" size="xs" onClick={clearError}>
              {l('忽略', 'Dismiss')}
            </Button>
            <Button variant="soft-warn" size="xs" onClick={() => void resumeRun()}>
              {l('继续会话', 'Resume')}
            </Button>
          </div>
        </div>
      )}

      {/* 4. Approval card (Contract B: optional reason, both Approve & Reject resume into running) */}
      {approval && (
        <div className="rt-card tone-warning" data-testid="card-approval">
          <div className="rt-card-head">
            <span className="rt-card-title">{l('高危操作审批', 'Approval required')}</span>
            <span className="rt-card-meta">{approval.tool}</span>
          </div>
          {approval.reason && <div className="rt-card-body">{approval.reason}</div>}
          <input
            className="rt-card-input"
            value={rejectReason}
            onChange={(e) => setRejectReason(e.target.value)}
            placeholder={l(
              '可选：填写拒绝理由或改向约束（如“仅改翼梢，保持翼根弦长”）',
              'Optional: redirect reason if rejecting…',
            )}
          />
          <div className="rt-card-actions">
            <Button
              variant="soft-danger"
              size="xs"
              onClick={() => {
                const r = rejectReason
                setRejectReason('')
                void decideApproval(approval.id, false, 'once', r)
              }}
            >
              {l('拒绝并改向', 'Reject')}
            </Button>
            <Button
              variant="primary"
              size="xs"
              onClick={() => {
                setRejectReason('')
                void decideApproval(approval.id, true, 'once')
              }}
            >
              {l('批准执行', 'Approve')}
            </Button>
          </div>
        </div>
      )}

      {/* 5. Active Clarification Question card (turns into inline prose record once submitted) */}
      {question && (
        <div className="rt-card tone-accent" data-testid="card-question">
          <div className="rt-card-head">
            <span className="rt-card-title">{l('需确认设计边界', 'Clarification needed')}</span>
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
                      {opt.recommended ? ` · ${l('推荐', 'Recommended')}` : ''}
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
              placeholder={l('或输入自定义数值/要求…', 'Or enter custom value…')}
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
              {l('提交并继续', 'Submit')}
            </Button>
          </div>
        </div>
      )}

      {/* 6. Paused task / budget card */}
      {snapshot.phase === 'paused' && (
        <div className="rt-card tone-warning" data-testid="card-paused">
          <div className="rt-card-head">
            <span className="rt-card-title">{l('长任务已暂停', 'Task paused')}</span>
            {task?.budget && (
              <span className="rt-card-meta">
                {task.budget.analysis_used}/{task.budget.analysis_limit} {l('求解', 'solves')}
              </span>
            )}
          </div>
          <div className="rt-card-body">
            {task?.objective ||
              l('已保留所有已验证中间结果，可随时继续执行。', 'Verified intermediate results are preserved.')}
          </div>
          <div className="rt-card-actions">
            <Button variant="primary" size="xs" onClick={() => void resumeRun()}>
              {l('继续执行', 'Resume')}
            </Button>
          </div>
        </div>
      )}

      {/* 7. Active SSOT Candidate Diff Card (when a candidate is in preview) */}
      {candSnapshot && !candOpened && snapshot.hasCandidate && (
        <div
          className={`rt-card${
            snapshot.phase === 'unconverged' || snapshot.phase === 'blocked'
              ? ' tone-danger'
              : snapshot.phase === 'stale' || snapshot.phase === 'pending_gate'
                ? ' tone-warning'
                : ''
          }`}
          data-testid="card-candidate-diff"
        >
          <div className="rt-card-head">
            <span className="rt-card-title">{candLabel || l('候选方案', 'Candidate')}</span>
            <span className="rt-card-meta">
              {candSnapshot.candidate_ref ?? candSnapshot.snapshot_sha256.slice(0, 8)}
            </span>
          </div>

          {candSnapshot.convergence && (
            <div className="rt-card-meta">
              {l('收敛性', 'Convergence')}:{' '}
              {(zh ? CONVERGENCE_ZH : CONVERGENCE_EN)[candSnapshot.convergence.grade] ??
                candSnapshot.convergence.grade}
              {typeof candSnapshot.convergence.max_log10_residual === 'number'
                ? ` (log10=${candSnapshot.convergence.max_log10_residual.toFixed(2)})`
                : ''}
            </div>
          )}

          {candSnapshot.parmDiff && candSnapshot.parmDiff.length > 0 && (
            <div className="cand-diff-list">
              {candSnapshot.parmDiff.slice(0, 8).map((row, idx) => (
                <div
                  key={`${row.geom_id}:${row.parm}:${idx}`}
                  className="cand-diff-row"
                  title={l('点击在 3D 视口高亮定位该部件', 'Click to focus this component in 3D')}
                  onClick={() => {
                    if (row.geom_id) focusGeom(row.geom_id)
                  }}
                >
                  <span>
                    {row.geom_name || row.geom_id}.{row.parm}
                    {row.source === 'link_cascade' && (
                      <span className="cand-badge-cascade">{l('联动', 'Link')}</span>
                    )}
                  </span>
                  <span className="cand-diff-vals">
                    {Number(row.old.toPrecision(4))} → {Number(row.val.toPrecision(4))}
                    {row.unit ?? ''}
                  </span>
                </div>
              ))}
            </div>
          )}

          <div className="rt-card-actions">
            <Button variant="ghost" size="xs" onClick={() => setDeckOpen(true, 'constraints')}>
              {l('查看约束表与极曲线', 'Open Constraints')}
            </Button>
          </div>
        </div>
      )}
    </>
  )
}
