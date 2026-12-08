import { useState } from 'react'
import { useCandidateApply } from '../../agent/candidateApply'
import { Button, Popover } from '../../design-system/primitives'
import { useHistoryStore } from '../../domain/history/historyStore'
import { useT } from '../../i18n'
import { useStore } from '../../store'

function fmtNum(v: number): string {
  if (!Number.isFinite(v)) return '—'
  const abs = Math.abs(v)
  if (abs === 0) return '0'
  if (abs >= 1000 || abs < 0.01) return v.toPrecision(4)
  return Number(v.toFixed(4)).toString()
}

function fmtTime(ts: number): string {
  const d = new Date(ts)
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

export function HistoryControls() {
  const [open, setOpen] = useState(false)
  const t = useT()
  const tree = useStore((s) => s.tree)
  const connected = useStore((s) => s.connected)

  const busy = useHistoryStore((s) => s.busy)
  const parmUndoSteps = useHistoryStore((s) => s.parmUndoSteps)
  const parmRedoSteps = useHistoryStore((s) => s.parmRedoSteps)
  const checkpoints = useHistoryStore((s) => s.checkpoints)
  const redoCheckpoints = useHistoryStore((s) => s.redoCheckpoints)
  const lastError = useHistoryStore((s) => s.lastError)
  const performUndo = useHistoryStore((s) => s.performUndo)
  const performRedo = useHistoryStore((s) => s.performRedo)
  const refreshNativeHistory = useHistoryStore((s) => s.refreshNativeHistory)
  const captureCheckpoint = useHistoryStore((s) => s.captureCheckpoint)
  const restoreCheckpointById = useHistoryStore((s) => s.restoreCheckpointById)

  const candidateUndo = useCandidateApply((s) => s.undo)

  const canUndoParm = Boolean(tree?.undo?.canUndo)
  const canRedoParm = Boolean(tree?.undo?.canRedo)
  const canUndoAny = canUndoParm || Boolean(candidateUndo) || checkpoints.length >= 2
  const canRedoAny = canRedoParm || redoCheckpoints.length >= 1

  const undoTitle = canUndoParm
    ? t('history.undoParam', { label: tree?.undo?.undoLabel || '' })
    : candidateUndo
      ? t('history.undoCandidate')
      : checkpoints.length >= 2
        ? t('history.undoStructural')
        : t('history.undoTooltip')

  const redoTitle = canRedoParm
    ? t('history.redoParam', { label: tree?.undo?.redoLabel || '' })
    : redoCheckpoints.length >= 1
      ? t('history.redoStructural')
      : t('history.redoTooltip')

  const handleOpenChange = (next: boolean) => {
    setOpen(next)
    if (next) void refreshNativeHistory()
  }

  return (
    <div style={{ display: 'inline-flex', alignItems: 'center', gap: 2 }}>
      <Button
        variant="ghost"
        size="xs"
        iconOnly
        disabled={!connected || busy || !canUndoAny}
        title={undoTitle}
        aria-label={t('history.undo')}
        data-testid="topbar-undo-btn"
        onClick={() => void performUndo()}
      >
        ↶
      </Button>
      <Button
        variant="ghost"
        size="xs"
        iconOnly
        disabled={!connected || busy || !canRedoAny}
        title={redoTitle}
        aria-label={t('history.redo')}
        data-testid="topbar-redo-btn"
        onClick={() => void performRedo()}
      >
        ↷
      </Button>

      <Popover
        open={open}
        onOpenChange={handleOpenChange}
        align="left"
        trigger={
          <Button
            variant="ghost"
            size="xs"
            disabled={!connected}
            title={t('history.openPanel')}
            data-testid="topbar-history-btn"
          >
            {t('history.button')}
            {(tree?.undo?.undoDepth ?? 0) > 0 && (
              <span style={{ marginLeft: 4, opacity: 0.7, fontSize: 10 }}>
                {tree?.undo?.undoDepth}
              </span>
            )}
          </Button>
        }
      >
        <div
          data-testid="history-panel"
          style={{
            width: 340,
            maxHeight: 420,
            overflowY: 'auto',
            padding: 10,
            display: 'flex',
            flexDirection: 'column',
            gap: 10,
            fontSize: 12,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
            <strong style={{ fontSize: 12 }}>
              {t('history.panelTitle')}
            </strong>
            <Button
              variant="ghost"
              size="xs"
              disabled={busy}
              data-testid="history-save-checkpoint-btn"
              onClick={() => {
                const label = t('history.manualCheckpoint', { time: fmtTime(Date.now()) })
                void captureCheckpoint('manual', label)
              }}
            >
              {t('history.addCheckpoint')}
            </Button>
          </div>

          {lastError && (
            <div className="files-banner is-error" role="alert">
              {lastError}
            </div>
          )}

          {/* Layer 1: Native ParmMgr parameter undo/redo stack */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <div style={{ fontSize: 11, color: 'var(--text-muted)', display: 'flex', justifyContent: 'space-between' }}>
              <span>{t('history.nativeStack')}</span>
              <span>
                {parmUndoSteps.length} / {parmRedoSteps.length}
              </span>
            </div>
            {parmUndoSteps.length === 0 && parmRedoSteps.length === 0 ? (
              <div style={{ color: 'var(--text-muted)', padding: '4px 0' }}>
                {t('history.noParmEdits')}
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                {parmRedoSteps
                  .slice()
                  .reverse()
                  .slice(0, 6)
                  .map((step, idx) => (
                    <div
                      key={`redo-${idx}-${step.id}`}
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        gap: 6,
                        padding: '3px 6px',
                        borderRadius: 4,
                        opacity: 0.55,
                        background: 'rgba(255,255,255,0.03)',
                      }}
                    >
                      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        ↷ {step.label}
                      </span>
                      <span style={{ fontFamily: 'var(--font-mono)', flexShrink: 0 }}>
                        {fmtNum(step.fromVal)} → {fmtNum(step.toVal)}
                      </span>
                    </div>
                  ))}
                {parmUndoSteps.slice(0, 10).map((step, idx) => (
                  <div
                    key={`undo-${idx}-${step.id}`}
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      gap: 6,
                      padding: '3px 6px',
                      borderRadius: 4,
                      background: idx === 0 ? 'rgba(99, 179, 237, 0.14)' : 'rgba(255,255,255,0.04)',
                    }}
                  >
                    <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {idx === 0 ? '● ' : '○ '}
                      {step.label}
                    </span>
                    <span style={{ fontFamily: 'var(--font-mono)', flexShrink: 0 }}>
                      {fmtNum(step.fromVal)} → {fmtNum(step.toVal)}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>

          <hr className="ws-menu-divider" />

          {/* Layer 2: Structural & AI checkpoints */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <div style={{ fontSize: 11, color: 'var(--text-muted)' }}>
              {t('history.structuralSection')}
            </div>
            {candidateUndo && (
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 6,
                  padding: '4px 6px',
                  borderRadius: 4,
                  background: 'rgba(139, 92, 246, 0.14)',
                }}
              >
                <span>{t('history.latestCandidateApply')}</span>
                <Button
                  variant="ghost"
                  size="xs"
                  disabled={busy}
                  onClick={() => void useHistoryStore.getState().revertCandidateApply()}
                >
                  {t('history.revert')}
                </Button>
              </div>
            )}
            {checkpoints.length === 0 ? (
              <div style={{ color: 'var(--text-muted)', padding: '4px 0' }}>
                {t('history.noCheckpoints')}
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                {checkpoints
                  .slice()
                  .reverse()
                  .map((ckpt) => (
                    <div
                      key={ckpt.id}
                      data-testid={`history-ckpt-${ckpt.kind}`}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 6,
                        padding: '4px 6px',
                        borderRadius: 4,
                        background: 'rgba(255,255,255,0.03)',
                      }}
                    >
                      <div style={{ minWidth: 0 }}>
                        <div style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {ckpt.label}
                        </div>
                        <div style={{ fontSize: 10, color: 'var(--text-muted)' }}>
                          {fmtTime(ckpt.createdAt)} · r{ckpt.rev} · {t('history.geomsCount', { count: ckpt.geomCount })}
                        </div>
                      </div>
                      <Button
                        variant="ghost"
                        size="xs"
                        disabled={busy}
                        onClick={() => {
                          setOpen(false)
                          void restoreCheckpointById(ckpt.id)
                        }}
                      >
                        {t('history.restore')}
                      </Button>
                    </div>
                  ))}
              </div>
            )}
          </div>
        </div>
      </Popover>
    </div>
  )
}
