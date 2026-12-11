/**
 * Collapsible Turn Process Timeline (DeepSeek Harness + T3 Code + OpenClaw pattern):
 * - Auto-expanded during active execution so users see live thinking, tools, Python scripts,
 *   and VSPAERO progress along a crisp vertical hairline.
 * - Auto-collapses into a single chevron summary row once the turn completes with a final answer.
 * - Manual toggle per turn is preserved; 1Hz elapsed ticker is isolated in <ElapsedTimer />.
 */
import { memo, useEffect, useState } from 'react'
import { useAgent } from '../../agent/store'
import { solverProgressText } from '../../agent/workbench/solverProgress'
import { useConsole } from '../../domain/console/consoleStore'
import type { ConversationTurn, ProcessStep } from '../../domain/projection/projectConversationTurns'
import { useT, type Locale } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'
import { RenderImageLightbox } from './RenderImageLightbox'
import { useArtifactImageUrl } from './useArtifactImageUrl'

function formatDurationCompact(ms: number | null | undefined): string {
  if (typeof ms !== 'number' || !Number.isFinite(ms) || ms <= 0) return ''
  if (ms < 1000) return `${Math.max(1, Math.round(ms))}ms`
  const sec = ms / 1000
  if (sec < 60) return `${sec.toFixed(1)}s`
  const m = Math.floor(sec / 60)
  const rem = Math.round(sec % 60)
  return `${m}m ${rem}s`
}

/** Isolated 1Hz leaf timer so ticking never re-renders Markdown or historical turns. */
export function ElapsedTimer({ startedAt }: { startedAt: number }) {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000)
    return () => window.clearInterval(id)
  }, [])
  return <span className="proc-time">{formatDurationCompact(Math.max(100, now - startedAt))}</span>
}

function ToolStepRow({
  step,
  locale,
  defaultExpanded,
}: {
  step: Extract<ProcessStep, { kind: 'tool' }>
  locale: Locale
  defaultExpanded: boolean
}) {
  const [manualOpen, setManualOpen] = useState<boolean | null>(null)
  const [copied, setCopied] = useState(false)
  const [lightboxOpen, setLightboxOpen] = useState(false)
  const projectId = useAgent((s) => s.projectId)
  const thumbUrl = useArtifactImageUrl(projectId, step.imageRef)
  const t = useT()

  const autoOpen = defaultExpanded || Boolean(step.imageRef)
  const open = manualOpen !== null ? manualOpen : autoOpen

  const hasDetail = Boolean(
    step.code || step.summary || step.error || step.imageRef || Object.keys(step.args).length > 0,
  )
  const solverLine = step.progress?.solver ? solverProgressText(step.progress.solver, locale) : ''
  const solverPct =
    step.progress?.solver?.caseIndex && step.progress?.solver?.caseCount
      ? Math.min(100, Math.round((step.progress.solver.caseIndex / step.progress.solver.caseCount) * 100))
      : null

  const statusGlyph =
    step.status === 'running' ? (
      <span className="proc-spinner" aria-hidden="true" />
    ) : step.status === 'ok' ? (
      <span className="proc-dot is-ok" aria-hidden="true">✓</span>
    ) : step.status === 'error' ? (
      <span className="proc-dot is-err" aria-hidden="true">✕</span>
    ) : (
      <span className="proc-dot is-stop" aria-hidden="true">■</span>
    )

  return (
    <div className={`proc-step is-tool status-${step.status}`}>
      <button
        type="button"
        className="proc-step-head"
        disabled={!hasDetail}
        onClick={() => hasDetail && setManualOpen((cur) => !(cur !== null ? cur : autoOpen))}
      >
        {statusGlyph}
        <span className="proc-step-title">{step.title}</span>
        {step.analyses.length > 0 && (
          <span className="proc-badges">
            {step.analyses.slice(0, 3).map((tag) => (
              <span key={tag} className="proc-badge">
                {tag}
              </span>
            ))}
          </span>
        )}
        <span className="proc-step-right">
          {step.status === 'running' ? (
            <ElapsedTimer startedAt={step.startedAt} />
          ) : step.durationMs !== null ? (
            <span className="proc-time">{formatDurationCompact(step.durationMs)}</span>
          ) : null}
          {hasDetail && <span className="proc-chev">{open ? '▾' : '▸'}</span>}
        </span>
      </button>

      {/* Live solver telemetry line while running */}
      {step.status === 'running' && (solverLine || step.progress?.detail) && (
        <div className="proc-live-sub">
          <div className="proc-live-text">{solverLine || step.progress?.detail}</div>
          {solverPct !== null && (
            <div className="proc-progress-track">
              <div className="proc-progress-fill" style={{ width: `${solverPct}%` }} />
            </div>
          )}
        </div>
      )}

      {/* Auto-show compact Python script preview while vsp_python is running, or full when expanded */}
      {(open || (step.status === 'running' && Boolean(step.code))) && (
        <div className="proc-step-body">
          {step.code && (
            <div className="proc-code-wrap">
              <div className="proc-code-head">
                <span>python</span>
                <div className="proc-code-acts">
                  <button
                    type="button"
                    onClick={() => {
                      void navigator.clipboard?.writeText(step.code!).then(() => {
                        setCopied(true)
                        window.setTimeout(() => setCopied(false), 1400)
                      })
                    }}
                  >
                    {copied ? t('turn.timeline.copied') : t('turn.timeline.copy')}
                  </button>
                  {step.args?.runtime !== 'engineering' &&
                    !/(?:^|\n)\s*(?:import|from)\s+(?:aerolib|aerosandbox|neuralfoil|casadi)\b/.test(step.code) && (
                      <button
                        type="button"
                        onClick={() => {
                          useConsole.getState().setActiveScriptPath(null)
                          useConsole.getState().requestScript(step.code!)
                          useLayoutStore.getState().setDeckOpen(true, 'python')
                        }}
                      >
                        {t('turn.timeline.openConsole')}
                      </button>
                    )}
                </div>
              </div>
              <pre className="proc-code">
                <code>{step.code}</code>
              </pre>
            </div>
          )}

          {step.imageRef && projectId && thumbUrl && (
            <div className="proc-render-card" data-testid="proc-render-card">
              <button
                type="button"
                className="proc-render-thumb-btn"
                title={t('turn.render.zoom')}
                onClick={() => setLightboxOpen(true)}
              >
                <img
                  className="proc-render-img"
                  src={thumbUrl}
                  alt={step.imageLabel || '4-view render'}
                  loading="lazy"
                />
              </button>
              <div className="proc-render-meta">
                <span className="proc-render-label">{step.imageLabel || '4-view render'}</span>
                {step.auditSummary && (
                  <span className="proc-audit-badges">
                    {step.auditSummary.detached === 0 &&
                    step.auditSummary.asymmetric === 0 &&
                    step.auditSummary.overhangs === 0 ? (
                      <span className="proc-audit-pill is-ok">{t('turn.render.auditOk')}</span>
                    ) : (
                      <>
                        {step.auditSummary.detached > 0 && (
                          <span className="proc-audit-pill is-warn">
                            {t('turn.render.detached', { count: step.auditSummary.detached })}
                          </span>
                        )}
                        {step.auditSummary.asymmetric > 0 && (
                          <span className="proc-audit-pill is-warn">
                            {t('turn.render.asym', { count: step.auditSummary.asymmetric })}
                          </span>
                        )}
                        {step.auditSummary.overhangs > 0 && (
                          <span className="proc-audit-pill is-warn">
                            {t('turn.render.overhang', { count: step.auditSummary.overhangs })}
                          </span>
                        )}
                      </>
                    )}
                  </span>
                )}
              </div>
              {lightboxOpen && (
                <RenderImageLightbox
                  projectId={projectId}
                  artifactRef={step.imageRef}
                  label={step.imageLabel || '4-view render'}
                  onClose={() => setLightboxOpen(false)}
                />
              )}
            </div>
          )}

          {step.error && <div className="proc-err">{step.error}</div>}
          {!step.error && step.summary && <div className="proc-summary">{step.summary}</div>}

          {!step.code && !step.summary && !step.error && !step.imageRef && Object.keys(step.args).length > 0 && (
            <pre className="proc-args">{JSON.stringify(step.args, null, 2).slice(0, 600)}</pre>
          )}
        </div>
      )}
    </div>
  )
}

function ThinkingStepRow({
  step,
  defaultExpanded,
}: {
  step: Extract<ProcessStep, { kind: 'thinking' }>
  defaultExpanded: boolean
}) {
  const [open, setOpen] = useState(defaultExpanded)
  const t = useT()
  const preview = step.text.replace(/\s+/g, ' ').slice(0, 80)

  return (
    <div className="proc-step is-thinking">
      <button type="button" className="proc-step-head" onClick={() => setOpen((v) => !v)}>
        <span className="proc-dot is-think" aria-hidden="true">◎</span>
        <span className="proc-step-title">
          {t('turn.timeline.thinking')}
          {!open && <span className="proc-think-preview"> · {preview}</span>}
        </span>
        <span className="proc-step-right">
          {step.durationMs !== null && (
            <span className="proc-time">{formatDurationCompact(step.durationMs)}</span>
          )}
          <span className="proc-chev">{open ? '▾' : '▸'}</span>
        </span>
      </button>
      {open && <div className="proc-think-body">{step.text}</div>}
    </div>
  )
}

export const TurnProcessTimeline = memo(function TurnProcessTimeline({
  turn,
  locale,
  onToggleCollapse,
}: {
  turn: ConversationTurn
  locale: Locale
  onToggleCollapse?: () => void
}) {
  const [manualOpen, setManualOpen] = useState<boolean | null>(null)
  const t = useT()

  if (turn.processSteps.length === 0) return null

  const isRunning = turn.status === 'running'
  const shouldAutoExpand = isRunning || (turn.status === 'error' && !turn.finalAnswer)
  const expanded = manualOpen !== null ? manualOpen : shouldAutoExpand

  const cats = turn.summaryCategories.join(' · ')
  const durStr = formatDurationCompact(turn.totalDurationMs)

  let headerText: string
  if (isRunning) {
    const latestTool = [...turn.processSteps].reverse().find((s) => s.kind === 'tool')
    headerText = latestTool
      ? t('turn.timeline.workingTool', { title: latestTool.title })
      : t('turn.timeline.thinkingPlanning')
  } else if (turn.status === 'stopped') {
    headerText = turn.toolCount
      ? t('turn.timeline.stoppedSteps', { count: turn.toolCount })
      : t('turn.timeline.stopped')
  } else if (turn.failedToolIndex !== null) {
    headerText = t('turn.timeline.completedError', {
      failed: turn.failedToolIndex,
      total: turn.toolCount,
    })
  } else if (turn.hasReasoning && turn.toolCount > 0) {
    headerText = cats
      ? t('turn.timeline.thoughtAndStepsCats', { count: turn.toolCount, cats })
      : t('turn.timeline.thoughtAndSteps', { count: turn.toolCount })
  } else if (turn.toolCount > 0) {
    headerText = cats
      ? t('turn.timeline.completedStepsCats', { count: turn.toolCount, cats })
      : t('turn.timeline.completedSteps', { count: turn.toolCount })
  } else if (turn.hasReasoning) {
    headerText = t('turn.timeline.finishedThinking')
  } else {
    headerText = t('turn.timeline.notes')
  }

  return (
    <div
      className={`proc-disclosure status-${turn.status}${expanded ? ' is-open' : ''}`}
      data-testid="turn-process-disclosure"
    >
      <button
        type="button"
        className="proc-header"
        aria-expanded={expanded}
        onClick={() => {
          onToggleCollapse?.()
          setManualOpen((cur) => !(cur !== null ? cur : shouldAutoExpand))
        }}
      >
        <span className="proc-header-left">
          {isRunning ? (
            <span className="proc-spinner" aria-hidden="true" />
          ) : (
            <span className="proc-header-chev" aria-hidden="true">
              {expanded ? '▾' : '▸'}
            </span>
          )}
          <span className="proc-header-label">{headerText}</span>
        </span>
        {durStr && <span className="proc-time">{durStr}</span>}
      </button>

      {expanded && (
        <div className="proc-rail">
          {turn.processSteps.map((step) => {
            if (step.kind === 'thinking') {
              return (
                <ThinkingStepRow
                  key={step.id}
                  step={step}
                  defaultExpanded={isRunning}
                />
              )
            }
            if (step.kind === 'tool') {
              return (
                <ToolStepRow
                  key={step.id}
                  step={step}
                  locale={locale}
                  defaultExpanded={step.status === 'error'}
                />
              )
            }
            if (step.kind === 'narration') {
              return (
                <div key={step.id} className="proc-step is-narration">
                  <span className="proc-dot is-note" aria-hidden="true">·</span>
                  <div className="proc-narration-text">{step.text}</div>
                </div>
              )
            }
            return (
              <div key={step.id} className="proc-step is-notice">
                <span className="proc-dot is-note" aria-hidden="true">ℹ</span>
                <div className="proc-notice-text">{step.text}</div>
              </div>
            )
          })}
        </div>
      )}
    </div>
  )
})
