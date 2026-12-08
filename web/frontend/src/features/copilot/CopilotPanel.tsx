import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { agentBase } from '../../agent/httpClient'
import { useAgent } from '../../agent/store'
import { Button } from '../../design-system/primitives'
import { useAgentStore } from '../../domain/agent/agentStore'
import { projectConversationTurns } from '../../domain/projection/projectConversationTurns'
import type { StudioSnapshot } from '../../domain/projection/selectStudioState'
import { useLocale, useT, type I18nKey } from '../../i18n'
import { Composer } from './Composer'
import { CopilotTokenStrip } from './CopilotTokenStrip'
import { DeliverableStrip } from './DeliverableStrip'
import { InlineContextStrip } from './InlineContextStrip'
import { LiveTurnTail } from './LiveTurnTail'
import { MarkdownView } from './MarkdownView'
import { RuntimeCards } from './RuntimeCards'
import { TurnProcessTimeline } from './TurnProcessTimeline'
import './copilot.css'

const STARTER_KEYS: readonly I18nKey[] = [
  'copilot.starter1',
  'copilot.starter2',
  'copilot.starter3',
]

export function CopilotPanel({ snapshot }: { snapshot: StudioSnapshot }) {
  const locale = useLocale((s) => s.locale)
  const t = useT()
  const events = useAgentStore((s) => s.events)
  const reasoningSnapshots = useAgentStore((s) => s.reasoningSnapshots)
  const partialStopTexts = useAgentStore((s) => s.partialStopTexts)
  const toolProgressByCallId = useAgentStore((s) => s.toolProgressByCallId)
  const optimisticAnswers = useAgentStore((s) => s.optimisticAnswers)
  const optimisticUserText = useAgentStore((s) => s.optimisticUserText)
  const runActive = useAgentStore((s) => s.runActive)
  const hasStreaming = useAgentStore((s) => Boolean(s.streaming))
  const sendTurn = useAgentStore((s) => s.sendTurn)
  const threads = useAgentStore((s) => s.threads)
  const activeThreadId = useAgentStore((s) => s.activeThreadId)
  const selectThread = useAgentStore((s) => s.selectThread)
  const createThread = useAgentStore((s) => s.createThread)
  const renameThread = useAgentStore((s) => s.renameThread)
  const deleteThread = useAgentStore((s) => s.deleteThread)
  const agentConnected = useAgent((s) => s.connected)
  const connectAgent = useAgent((s) => s.connect)
  const projectId = useAgent((s) => s.projectId)
  const projects = useAgent((s) => s.projects)
  const selectProject = useAgent((s) => s.selectProject)

  const [renamingThread, setRenamingThread] = useState(false)
  const [renameDraft, setRenameDraft] = useState('')
  const [confirmDeleteThread, setConfirmDeleteThread] = useState(false)

  const feedRef = useRef<HTMLDivElement>(null)
  const isStickyRef = useRef(true)
  const suppressUnlockUntilRef = useRef(0)
  const [showScrollBottom, setShowScrollBottom] = useState(false)

  // Pure memoized turn projection — NEVER re-runs on 20Hz ephemeral streaming tokens!
  const turns = useMemo(
    () =>
      projectConversationTurns({
        events,
        reasoningSnapshots,
        partialStopTexts,
        toolProgressByCallId,
        optimisticAnswers,
        runActive,
        locale,
      }),
    [events, reasoningSnapshots, partialStopTexts, toolProgressByCallId, optimisticAnswers, runActive, locale],
  )

  const protectCollapseScroll = useCallback(() => {
    suppressUnlockUntilRef.current = performance.now() + 260
  }, [])

  const scrollToBottom = useCallback(() => {
    const el = feedRef.current
    if (!el) return
    isStickyRef.current = true
    setShowScrollBottom(false)
    el.scrollTop = el.scrollHeight
  }, [])

  // Re-pin unconditionally when user submits a new message
  useEffect(() => {
    if (optimisticUserText) scrollToBottom()
  }, [optimisticUserText, scrollToBottom])

  // Protect sticky state briefly when a turn finishes and auto-collapses its process timeline
  const prevRunActiveRef = useRef(runActive)
  useEffect(() => {
    if (prevRunActiveRef.current && !runActive) {
      protectCollapseScroll()
    }
    prevRunActiveRef.current = runActive
  }, [runActive, protectCollapseScroll])

  // Smart sticky scroll: follow durable turn updates when pinned near bottom
  useEffect(() => {
    const el = feedRef.current
    if (!el || !isStickyRef.current) return
    el.scrollTop = el.scrollHeight
  }, [turns.length, events.length, hasStreaming, snapshot.phase])

  // Follow high-frequency 20Hz streaming deltas imperatively (ZERO React re-render of CopilotPanel!)
  useEffect(() => {
    let raf: number | null = null
    const unsub = useAgentStore.subscribe((state, prev) => {
      if (state.streaming === prev.streaming || !state.streaming || !isStickyRef.current) return
      if (raf !== null) return
      raf = window.requestAnimationFrame(() => {
        raf = null
        const el = feedRef.current
        if (el && isStickyRef.current) el.scrollTop = el.scrollHeight
      })
    })
    return () => {
      unsub()
      if (raf !== null) window.cancelAnimationFrame(raf)
    }
  }, [])

  const handleFeedScroll = () => {
    const el = feedRef.current
    if (!el) return
    const distFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight
    const nearBottom = distFromBottom < 48
    if (nearBottom) {
      isStickyRef.current = true
      setShowScrollBottom(false)
    } else if (performance.now() > suppressUnlockUntilRef.current) {
      isStickyRef.current = false
      setShowScrollBottom(true)
    }
  }

  const lastTurn = turns.at(-1)
  const hasActiveTurnSteps = Boolean(lastTurn && lastTurn.status === 'running' && lastTurn.processSteps.length > 0)
  const isEmpty = turns.length === 0 && !optimisticUserText && !runActive && !hasStreaming
  const activeThread = threads.find((t) => t.id === activeThreadId) ?? null
  const activeProjects = projects.filter((p) => p.status !== 'archived' || p.id === projectId)

  const handleRenameSubmit = async () => {
    if (!activeThreadId || !renameDraft.trim()) {
      setRenamingThread(false)
      return
    }
    await renameThread(activeThreadId, renameDraft.trim())
    setRenamingThread(false)
  }

  return (
    <div className="copilot" data-testid="agent-drawer">
      {agentConnected && projectId && (
        <div
          data-testid="copilot-header-bar"
          style={{
            display: 'flex',
            flexDirection: 'column',
            gap: 4,
            padding: '6px 8px',
            borderBottom: '1px solid var(--border-subtle, rgba(255,255,255,0.08))',
            background: 'var(--bg-elevated, rgba(255,255,255,0.02))',
            flexShrink: 0,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
            <span style={{ fontSize: 10, color: 'var(--text-muted)', flexShrink: 0 }}>
              {t('copilot.projLabel')}
            </span>
            <select
              aria-label={t('copilot.switchProjectAria')}
              data-testid="copilot-project-select"
              value={projectId}
              disabled={runActive}
              onChange={(e) => void selectProject(e.target.value)}
              style={{
                flex: 1,
                minWidth: 0,
                fontSize: 11,
                padding: '2px 4px',
                borderRadius: 4,
                background: 'var(--bg-input, rgba(0,0,0,0.25))',
                color: 'inherit',
                border: '1px solid var(--border-subtle, rgba(255,255,255,0.1))',
              }}
            >
              {activeProjects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                  {p.status === 'archived' ? t('copilot.archivedParen') : ''}
                </option>
              ))}
            </select>
          </div>

          <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
            {renamingThread ? (
              <>
                <input
                  type="text"
                  value={renameDraft}
                  data-testid="copilot-thread-rename-input"
                  autoFocus
                  onChange={(e) => setRenameDraft(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') void handleRenameSubmit()
                    if (e.key === 'Escape') setRenamingThread(false)
                  }}
                  style={{
                    flex: 1,
                    minWidth: 0,
                    fontSize: 11,
                    padding: '2px 5px',
                    borderRadius: 4,
                  }}
                />
                <Button variant="accent" size="xs" onClick={() => void handleRenameSubmit()}>
                  ✓
                </Button>
                <Button variant="ghost" size="xs" onClick={() => setRenamingThread(false)}>
                  ✕
                </Button>
              </>
            ) : (
              <>
                <select
                  aria-label={t('copilot.switchThreadAria')}
                  data-testid="copilot-thread-select"
                  value={activeThreadId ?? ''}
                  onChange={(e) => {
                    setConfirmDeleteThread(false)
                    if (e.target.value) void selectThread(e.target.value)
                  }}
                  style={{
                    flex: 1,
                    minWidth: 0,
                    fontSize: 11,
                    padding: '2px 4px',
                    borderRadius: 4,
                    background: 'var(--bg-input, rgba(0,0,0,0.25))',
                    color: 'inherit',
                    border: '1px solid var(--border-subtle, rgba(255,255,255,0.1))',
                  }}
                >
                  {threads.map((th) => (
                    <option key={th.id} value={th.id}>
                      {th.title || t('copilot.untitledThread')}
                    </option>
                  ))}
                </select>
                <Button
                  variant="ghost"
                  size="xs"
                  iconOnly
                  title={t('copilot.newThread')}
                  data-testid="copilot-thread-new-btn"
                  onClick={() => {
                    setConfirmDeleteThread(false)
                    void createThread(projectId).then((created) => {
                      if (created) void selectThread(created.id)
                    })
                  }}
                >
                  +
                </Button>
                <Button
                  variant="ghost"
                  size="xs"
                  iconOnly
                  disabled={!activeThread}
                  title={t('copilot.renameThread')}
                  data-testid="copilot-thread-rename-btn"
                  onClick={() => {
                    if (!activeThread) return
                    setRenameDraft(activeThread.title || '')
                    setRenamingThread(true)
                    setConfirmDeleteThread(false)
                  }}
                >
                  ✎
                </Button>
                <Button
                  variant="ghost"
                  size="xs"
                  iconOnly
                  disabled={!activeThreadId}
                  title={t('copilot.exportThreadMd')}
                  data-testid="copilot-thread-export-btn"
                  onClick={() => {
                    if (!activeThreadId) return
                    window.open(
                      `${agentBase()}/api/agent3/threads/${encodeURIComponent(activeThreadId)}/export.md`,
                      '_blank',
                      'noopener,noreferrer',
                    )
                  }}
                >
                  ↓
                </Button>
                <Button
                  variant="ghost"
                  size="xs"
                  iconOnly
                  disabled={!activeThreadId || runActive}
                  title={t('copilot.deleteThread')}
                  data-testid="copilot-thread-delete-btn"
                  onClick={() => setConfirmDeleteThread((v) => !v)}
                >
                  ×
                </Button>
              </>
            )}
          </div>

          {confirmDeleteThread && activeThreadId && (
            <div
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 6,
                padding: '4px 6px',
                borderRadius: 4,
                background: 'rgba(239, 68, 68, 0.14)',
                fontSize: 11,
              }}
            >
              <span>{t('copilot.deleteThreadConfirm')}</span>
              <span style={{ display: 'inline-flex', gap: 4 }}>
                <Button
                  variant="ghost"
                  size="xs"
                  onClick={() => setConfirmDeleteThread(false)}
                >
                  {t('delete.cancel')}
                </Button>
                <Button
                  variant="accent"
                  size="xs"
                  data-testid="copilot-thread-delete-confirm"
                  onClick={() => {
                    setConfirmDeleteThread(false)
                    void deleteThread(activeThreadId)
                  }}
                >
                  {t('delete.confirm')}
                </Button>
              </span>
            </div>
          )}
        </div>
      )}
      <CopilotTokenStrip />
      <div className="copilot-feed-wrap">
        <div ref={feedRef} className="copilot-feed" onScroll={handleFeedScroll}>
          {!agentConnected && isEmpty ? (
            <div className="copilot-zero">
              <div className="copilot-zero-title">
                {t('copilot.offlineTitle')}
              </div>
              <div className="copilot-zero-sub">
                {t('copilot.offlineSub')}
              </div>
              <div>
                <Button variant="accent" size="xs" onClick={() => void connectAgent()}>
                  {t('copilot.connectBackendBtn')}
                </Button>
              </div>
            </div>
          ) : isEmpty ? (
            <div className="copilot-zero">
              <div className="copilot-zero-title">
                {t('copilot.emptyTitle')}
              </div>
              <div className="copilot-zero-sub">
                {t('copilot.emptySub')}
              </div>
              <div className="copilot-starters">
                {STARTER_KEYS.map((key) => {
                  const prompt = t(key)
                  return (
                    <button
                      key={key}
                      type="button"
                      className="copilot-starter"
                      onClick={() => void sendTurn(prompt)}
                    >
                      {prompt}
                    </button>
                  )
                })}
              </div>
            </div>
          ) : (
            turns.map((turn) => (
              <div key={turn.id} className="turn-block">
                {turn.userText && <div className="msg-user">{turn.userText}</div>}

                <TurnProcessTimeline
                  turn={turn}
                  locale={locale}
                  onToggleCollapse={protectCollapseScroll}
                />

                {/* Answered or cancelled clarification questions stay inline in prose style */}
                {turn.questions
                  .filter((q) => q.status !== 'pending')
                  .map((q) => {
                    const chosen = [...q.answerLabels, ...(q.customText ? [q.customText] : [])].join(' · ')
                    return (
                      <div key={q.questionId} className="qa-record" data-testid="answered-question-record">
                        <div className="qa-record-q">
                          <span className="qa-record-tag">
                            {q.status === 'cancelled'
                              ? t('copilot.qaCancelled')
                              : t('copilot.qaConfirmed')}
                          </span>
                          <span>{q.question}</span>
                        </div>
                        {chosen && <div className="qa-record-a">{chosen}</div>}
                      </div>
                    )
                  })}

                {turn.finalAnswer && (
                  <div className="msg-assistant">
                    <MarkdownView text={turn.finalAnswer} />
                    {turn.isPartialAnswer && (
                      <div className="turn-stopped-tag">
                        {t('copilot.stoppedTag')}
                      </div>
                    )}
                  </div>
                )}

                {!turn.finalAnswer && turn.status === 'stopped' && (
                  <div className="turn-stopped-tag">
                    {t('copilot.stoppedTag')}
                  </div>
                )}
              </div>
            ))
          )}

          {optimisticUserText && (
            <div className="msg-user" style={{ opacity: 0.72 }}>
              {optimisticUserText}
            </div>
          )}

          <LiveTurnTail hasActiveTurnSteps={hasActiveTurnSteps} />
          <DeliverableStrip events={events} />
          <RuntimeCards snapshot={snapshot} />
        </div>

        {showScrollBottom && (
          <button
            type="button"
            className="feed-scroll-btn"
            onClick={scrollToBottom}
            aria-label={t('copilot.scrollBottomAria')}
          >
            ↓ {t('copilot.scrollBottomLabel')}
          </button>
        )}
      </div>

      <InlineContextStrip staleCandidate={snapshot.isStaleCandidate} />
      <Composer />
    </div>
  )
}
