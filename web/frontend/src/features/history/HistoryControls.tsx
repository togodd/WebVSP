import { useState } from 'react'
import { useCandidateApply } from '../../agent/candidateApply'
import { Button, Popover } from '../../design-system/primitives'
import { useHistoryStore } from '../../domain/history/historyStore'
import { useLocale } from '../../i18n'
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
  const zh = useLocale((s) => s.locale === 'zh')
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
    ? `${zh ? '撤销参数修改' : 'Undo parameter'}: ${tree?.undo?.undoLabel || ''} (Ctrl+Z)`
    : candidateUndo
      ? `${zh ? '撤销 AI 候选应用' : 'Undo AI candidate apply'} (Ctrl+Z)`
      : checkpoints.length >= 2
        ? `${zh ? '撤销结构变更' : 'Undo structural change'} (Ctrl+Z)`
        : zh
          ? '撤销 (Ctrl+Z)'
          : 'Undo (Ctrl+Z)'

  const redoTitle = canRedoParm
    ? `${zh ? '重做参数修改' : 'Redo parameter'}: ${tree?.undo?.redoLabel || ''} (Ctrl+Shift+Z)`
    : redoCheckpoints.length >= 1
      ? `${zh ? '重做结构变更' : 'Redo structural change'} (Ctrl+Shift+Z)`
      : zh
        ? '重做 (Ctrl+Shift+Z)'
        : 'Redo (Ctrl+Shift+Z)'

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
        aria-label={zh ? '撤销' : 'Undo'}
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
        aria-label={zh ? '重做' : 'Redo'}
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
            title={zh ? '打开统一修改历史与检查点面板' : 'Open unified undo history & checkpoints'}
            data-testid="topbar-history-btn"
          >
            {zh ? '历史' : 'History'}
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
              {zh ? '修改历史与检查点' : 'Undo History & Checkpoints'}
            </strong>
            <Button
              variant="ghost"
              size="xs"
              disabled={busy}
              data-testid="history-save-checkpoint-btn"
              onClick={() => {
                const label = `${zh ? '手动检查点' : 'Checkpoint'} (${fmtTime(Date.now())})`
                void captureCheckpoint('manual', label)
              }}
            >
              {zh ? '+ 检查点' : '+ Checkpoint'}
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
              <span>{zh ? '原生参数撤销栈（不丢锁与预览态）' : 'Native Parameter Stack (Zero-Reload)'}</span>
              <span>
                {parmUndoSteps.length} / {parmRedoSteps.length}
              </span>
            </div>
            {parmUndoSteps.length === 0 && parmRedoSteps.length === 0 ? (
              <div style={{ color: 'var(--text-muted)', padding: '4px 0' }}>
                {zh ? '暂无可撤销参数修改' : 'No parameter edits recorded yet'}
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
              {zh ? '结构与 AI 检查点' : 'Structural & AI Checkpoints'}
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
                <span>{zh ? '最近一次 AI 候选应用' : 'Latest AI Candidate Apply'}</span>
                <Button
                  variant="ghost"
                  size="xs"
                  disabled={busy}
                  onClick={() => void useHistoryStore.getState().revertCandidateApply()}
                >
                  {zh ? '撤回' : 'Revert'}
                </Button>
              </div>
            )}
            {checkpoints.length === 0 ? (
              <div style={{ color: 'var(--text-muted)', padding: '4px 0' }}>
                {zh ? '暂无结构检查点' : 'No checkpoints captured yet'}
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
                          {fmtTime(ckpt.createdAt)} · r{ckpt.rev} · {ckpt.geomCount}{' '}
                          {zh ? '部件' : 'geoms'}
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
                        {zh ? '恢复' : 'Restore'}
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
