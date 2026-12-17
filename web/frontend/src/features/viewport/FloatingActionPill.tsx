/**
 * Single Centered Floating Polymorphic Action Pill:
 * Purely projected from selectStudioState() — covers all 11 runtime states
 * with ZERO window.confirm dialogs and explicit AdvLink / Stale / Gate safety.
 */
import { useState } from 'react'
import {
  applyCandidateToLive,
  CandidateConflict,
  captureLiveBase,
} from '../../agent/candidateApply'
import { useCandidateView } from '../../agent/candidateView'
import { openCandidateAsModel, saveCandidateCopyOnly } from '../../agent/designBridge'
import { reconnectAgentBridge } from '../../agent/bridge'
import { useAgent } from '../../agent/store'
import { Button } from '../../design-system/primitives'
import { useAgentStore } from '../../domain/agent/agentStore'
import { useHistoryStore } from '../../domain/history/historyStore'
import type { ActionPillSpec, StudioSnapshot } from '../../domain/projection/selectStudioState'
import { useT } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'
import { useStore } from '../../store'
import { useWorkspaceFiles } from '../../workspace/store'

export function FloatingActionPill({ snapshot }: { snapshot: StudioSnapshot }) {
  const t = useT()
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
        case 'apply': {
          if (!candSnapshot) return
          const base = candSnapshot.applyBase ?? await captureLiveBase().catch(() => null)
          if (!base) {
            throw new CandidateConflict('patch', t('vp.pillMissingBaseline'))
          }
          await applyCandidateToLive(candSnapshot, base)
          flash(t('vp.pillApplied'))
          break
        }
        case 'save_copy': {
          const res = await saveCandidateCopyOnly()
          if (res.ok) {
            void useWorkspaceFiles.getState().refresh(true)
            flash(t('vp.pillSavedCopy', { path: res.path ?? '' }))
          } else {
            flash(res.message || t('vp.pillSaveCopyFailed'))
          }
          break
        }
        case 'save_and_open': {
          const res = await openCandidateAsModel()
          if (res.ok) {
            void useWorkspaceFiles.getState().refresh(true)
            flash(t('vp.pillSavedAndOpened', { path: res.path ?? '' }))
          } else {
            flash(res.message || t('vp.pillSaveAndOpenFailed'))
          }
          break
        }
        case 'undo': {
          const ok = await useHistoryStore.getState().revertCandidateApply()
          if (ok) {
            flash(t('vp.pillUndone'))
          } else {
            const err = useHistoryStore.getState().lastError
            if (err) flash(err)
          }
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
          useAgentStore.getState().clearError()
          reconnectAgentBridge()
          await connectAgent()
          reconnectStream()
          await loadTree().catch(() => {})
          flash(t('vp.pillReconnecting'))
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
          await sendTurn(t('vp.pillRecomputePrompt'))
          break
        }
        case 'inspect_live': {
          await loadTree()
          setCandMode('current')
          focusAi()
          flash(t('vp.pillLiveRefreshed'))
          break
        }
        case 'open_constraints': {
          setDeckOpen(true, 'aero')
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
            <div className="vp-pill-compare" role="group" aria-label={t('vp.pillCompareAria')}>
              {(
                [
                  ['current', t('vp.pillCompareLive')],
                  ['overlay', t('vp.pillCompareOverlay')],
                  ['candidate', t('vp.pillCompareCand')],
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
