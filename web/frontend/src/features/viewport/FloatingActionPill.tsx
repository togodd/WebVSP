/**
 * Single Centered Floating Polymorphic Action Pill:
 * Purely projected from selectStudioState() — covers all 11 runtime states
 * with ZERO window.confirm dialogs and explicit AdvLink / Stale / Gate safety.
 */
import { useState } from 'react'
import {
  applyCandidateToLive,
  CandidateConflict,
  undoCandidateApply,
} from '../../agent/candidateApply'
import { useCandidateView } from '../../agent/candidateView'
import { openCandidateAsModel, saveCandidateCopyOnly } from '../../agent/designBridge'
import { useAgent } from '../../agent/store'
import { Button } from '../../design-system/primitives'
import { useAgentStore } from '../../domain/agent/agentStore'
import type { ActionPillSpec, StudioSnapshot } from '../../domain/projection/selectStudioState'
import { useLocale } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'
import { useStore } from '../../store'
import { useWorkspaceFiles } from '../../workspace/store'

export function FloatingActionPill({ snapshot }: { snapshot: StudioSnapshot }) {
  const zh = useLocale((s) => s.locale === 'zh')
  const stopRun = useAgentStore((s) => s.stopRun)
  const stopping = useAgentStore((s) => s.stopping)
  const resumeRun = useAgentStore((s) => s.resumeRun)
  const sendTurn = useAgentStore((s) => s.sendTurn)
  const reconnectStream = useAgentStore((s) => s.reconnectStream)
  const connectAgent = useAgent((s) => s.connect)
  const loadTree = useStore((s) => s.loadTree)

  const candMode = useCandidateView((s) => s.mode)
  const setCandMode = useCandidateView((s) => s.setMode)
  const candSnapshot = useCandidateView((s) => s.snapshot)
  const clearCandidate = useCandidateView((s) => s.clear)

  const focusAi = useLayoutStore((s) => s.focusAi)
  const setDeckOpen = useLayoutStore((s) => s.setDeckOpen)

  const [busy, setBusy] = useState(false)
  const [feedback, setFeedback] = useState('')

  const pill = snapshot.actionPill
  if (!pill.visible) return null

  const flash = (msg: string) => {
    setFeedback(msg)
    window.setTimeout(() => setFeedback((cur) => (cur === msg ? '' : cur)), 3800)
  }

  const runAction = async (
    action?: ActionPillSpec['primaryAction'] | ActionPillSpec['secondaryAction'],
  ) => {
    if (!action || busy) return
    setBusy(true)
    try {
      switch (action) {
        case 'apply':
        case 'apply_anyway': {
          if (!candSnapshot) return
          if (candSnapshot.applyMode !== 'patch_edit' || !candSnapshot.applyBase) {
            throw new CandidateConflict(
              'patch',
              zh
                ? '缺少冻结基线凭据，为保护实时模型未直接覆盖。请使用「另存并打开副本」或重新生成补丁。'
                : 'Frozen live baseline unavailable; use Save & Open Copy or regenerate patch.',
            )
          }
          await applyCandidateToLive(candSnapshot)
          flash(zh ? '已应用候选到实时模型（可一键撤销）' : 'Candidate applied (Undo available)')
          break
        }
        case 'save_copy': {
          const res = await saveCandidateCopyOnly()
          if (res.ok) {
            void useWorkspaceFiles.getState().refresh(true)
            flash(zh ? `已另存副本到工作区（未改动当前画布）：${res.path}` : `Saved copy to workspace: ${res.path}`)
          } else {
            flash(res.message || (zh ? '另存副本失败' : 'Failed to save copy'))
          }
          break
        }
        case 'save_and_open': {
          const res = await openCandidateAsModel()
          if (res.ok) {
            void useWorkspaceFiles.getState().refresh(true)
            flash(zh ? `已另存并打开副本：${res.path}` : `Saved & opened copy: ${res.path}`)
          } else {
            flash(res.message || (zh ? '另存并打开副本失败' : 'Failed to save & open copy'))
          }
          break
        }
        case 'undo': {
          await undoCandidateApply()
          flash(zh ? '已无损撤销候选应用并恢复基线' : 'Undone apply and restored baseline')
          break
        }
        case 'stop': {
          await stopRun('stop')
          break
        }
        case 'resume': {
          await resumeRun()
          break
        }
        case 'reconnect': {
          await connectAgent()
          reconnectStream()
          await loadTree().catch(() => {})
          flash(zh ? '已尝试重连引擎与后端' : 'Reconnecting engine & backend')
          break
        }
        case 'focus_approval':
        case 'focus_question':
        case 'focus_ai': {
          focusAi()
          break
        }
        case 'recompute': {
          focusAi()
          await sendTurn(
            zh
              ? '我已手动调整了实时模型参数，请冻结最新实时模型，保留我的手工修改与锁定参数，按上一轮相同的分析范围重新应用此前的候选改动（不要追加未请求的求解）。'
              : 'I manually edited the live model. Please freeze the updated live model, preserve my manual edits and pinned parameters, and reapply the previous candidate changes using the same analysis scope as before (do not add unrequested solver runs).',
          )
          break
        }
        case 'inspect_live': {
          await loadTree()
          setCandMode('current')
          focusAi()
          flash(zh ? '已重新读取实时模型，请核对回执后再决定后续操作' : 'Live model refreshed; verify receipt before retrying')
          break
        }
        case 'open_constraints': {
          setDeckOpen(true, 'constraints')
          break
        }
        case 'clear_candidate': {
          clearCandidate()
          break
        }
      }
    } catch (err) {
      if (err instanceof CandidateConflict) {
        flash(err.message)
      } else {
        flash(err instanceof Error ? err.message : String(err))
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      {feedback && (
        <div className="vp-pill-feedback" role="status" data-testid="pill-feedback">
          {feedback}
        </div>
      )}
      <div className="vp-action-pill-wrap">
        <div className={`vp-action-pill tone-${pill.tone}`} data-testid="floating-action-pill">
          <span className="vp-pill-dot" aria-hidden="true" />
          <span className="vp-pill-label" title={pill.label}>
            {pill.label}
          </span>

          {pill.showCompareToggle && (
            <div className="vp-pill-compare" role="group" aria-label={zh ? '对比视图' : 'Compare mode'}>
              {(
                [
                  ['current', zh ? '当前' : 'Live'],
                  ['overlay', zh ? '叠影' : 'Overlay'],
                  ['candidate', zh ? '候选' : 'Cand'],
                ] as const
              ).map(([m, text]) => (
                <button
                  key={m}
                  type="button"
                  data-testid={`pill-compare-${m}`}
                  className={candMode === m ? 'is-active' : ''}
                  onClick={() => setCandMode(m)}
                >
                  {text}
                </button>
              ))}
            </div>
          )}

          <div className="vp-pill-actions">
            {pill.secondaryAction && pill.secondaryLabel && (
              <Button
                variant="ghost"
                size="xs"
                data-testid="pill-secondary-btn"
                disabled={busy}
                onClick={() => void runAction(pill.secondaryAction)}
              >
                {pill.secondaryLabel}
              </Button>
            )}
            {pill.primaryAction && pill.primaryLabel && (
              <Button
                variant={
                  pill.tone === 'danger'
                    ? 'soft-danger'
                    : pill.tone === 'warning'
                      ? 'soft-warn'
                      : 'primary'
                }
                size="xs"
                data-testid="pill-primary-btn"
                disabled={busy || (pill.primaryAction === 'stop' && stopping)}
                onClick={() => void runAction(pill.primaryAction)}
              >
                {pill.primaryLabel}
              </Button>
            )}
          </div>
        </div>
      </div>
    </>
  )
}
