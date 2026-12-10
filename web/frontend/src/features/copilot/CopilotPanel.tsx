import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { agentBase } from '../../agent/httpClient'
import { useAgent } from '../../agent/store'
import { Button, Popover } from '../../design-system/primitives'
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

  const [historyOpen, setHistoryOpen] = useState(false)
  const [threadQuery, setThreadQuery] = useState('')
  const [renamingThreadId, setRenamingThreadId] = useState<string | null>(null)
  const [renameDraft, setRenameDraft] = useState('')
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null)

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
  const activeThread = threads.find((th) => th.id === activeThreadId) ?? null
  const filteredThreads = useMemo(() => {
    const q = threadQuery.trim().toLowerCase()
    if (!q) return threads
    return threads.filter((th) => (th.title || '').toLowerCase().includes(q))
  }, [threads, threadQuery])

  const handleRenameSubmit = async (id: string) => {
    const trimmed = renameDraft.trim()
    if (!trimmed) {
      setRenamingThreadId(null)
      return
    }
    await renameThread(id, trimmed)
    setRenamingThreadId(null)
  }

  return (
    <div className="copilot" data-testid="agent-drawer">
      {agentConnected && projectId && (
        <div className="copilot-session-bar" data-testid="copilot-header-bar">
          <Popover
            open={historyOpen}
            onOpenChange={(next) => {
              setHistoryOpen(next)
              if (!next) {
                setThreadQuery('')
                setRenamingThreadId(null)
                setConfirmDeleteId(null)
              }
            }}
            align="left"
            trigger={
              <button
                type="button"
                className="copilot-session-trigger"
                data-testid="copilot-thread-select"
                aria-label={t('copilot.switchThreadAria')}
                title={activeThread?.title || t('copilot.newThreadTitle')}
              >
                <span className="copilot-session-title">
                  {activeThread?.title || t('copilot.newThreadTitle')}
                </span>
                <span className="copilot-session-chev" aria-hidden="true">▾</span>
              </button>
            }
          >
            <div className="copilot-thread-pop" data-testid="copilot-thread-popover">
              {threads.length > 4 && (
                <input
                  type="text"
                  className="copilot-thread-search"
                  value={threadQuery}
                  onChange={(e) => setThreadQuery(e.target.value)}
                  placeholder={t('copilot.searchThreadsPlaceholder')}
                  autoFocus
                />
              )}
              <div className="copilot-thread-list">
                {filteredThreads.map((th) => {
                  const isCurrent = th.id === activeThreadId
                  if (renamingThreadId === th.id) {
                    return (
                      <div key={th.id} className="copilot-thread-inline-edit">
                        <input
                          type="text"
                          value={renameDraft}
                          data-testid="copilot-thread-rename-input"
                          autoFocus
                          onChange={(e) => setRenameDraft(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter') void handleRenameSubmit(th.id)
                            if (e.key === 'Escape') setRenamingThreadId(null)
                          }}
                        />
                        <Button variant="accent" size="xs" onClick={() => void handleRenameSubmit(th.id)}>✓</Button>
                        <Button variant="ghost" size="xs" onClick={() => setRenamingThreadId(null)}>✕</Button>
                      </div>
                    )
                  }
                  if (confirmDeleteId === th.id) {
                    return (
                      <div key={th.id} className="copilot-thread-confirm">
                        <span>{t('copilot.deleteThreadConfirm')}</span>
                        <span className="copilot-thread-confirm-btns">
                          <Button variant="ghost" size="xs" onClick={() => setConfirmDeleteId(null)}>
                            {t('delete.cancel')}
                          </Button>
                          <Button
                            variant="accent"
                            size="xs"
                            data-testid="copilot-thread-delete-confirm"
                            onClick={() => {
                              setConfirmDeleteId(null)
                              void deleteThread(th.id)
                            }}
                          >
                            {t('delete.confirm')}
                          </Button>
                        </span>
                      </div>
                    )
                  }
                  return (
                    <div
                      key={th.id}
                      className={`copilot-thread-row${isCurrent ? ' is-active' : ''}`}
                      onClick={() => {
                        if (!isCurrent) void selectThread(th.id)
                        setHistoryOpen(false)
                      }}
                    >
                      <span className="copilot-thread-row-title">
                        {th.title || t('copilot.untitledThread')}
                      </span>
                      <span className="copilot-thread-row-acts" onClick={(e) => e.stopPropagation()}>
                        <button
                          type="button"
                          className="copilot-thread-act"
                          title={t('copilot.renameThread')}
                          data-testid="copilot-thread-rename-btn"
                          onClick={() => {
                            setRenameDraft(th.title || '')
                            setRenamingThreadId(th.id)
                            setConfirmDeleteId(null)
                          }}
                        >
                          ✎
                        </button>
                        <button
                          type="button"
                          className="copilot-thread-act"
                          title={t('copilot.exportThreadMd')}
                          data-testid="copilot-thread-export-btn"
                          onClick={() => {
                            window.open(
                              `${agentBase()}/api/agent3/threads/${encodeURIComponent(th.id)}/export.md`,
                              '_blank',
                              'noopener,noreferrer',
                            )
                          }}
                        >
                          ↓
                        </button>
                        <button
                          type="button"
                          className="copilot-thread-act is-danger"
                          disabled={runActive && isCurrent}
                          title={t('copilot.deleteThread')}
                          data-testid="copilot-thread-delete-btn"
                          onClick={() => setConfirmDeleteId(th.id)}
                        >
                          ×
                        </button>
                      </span>
                    </div>
                  )
                })}
              </div>
            </div>
          </Popover>

          <div className="copilot-session-right">
            <CopilotTokenStrip />
            <Button
              variant="ghost"
              size="xs"
              iconOnly
              title={t('copilot.newThread')}
              data-testid="copilot-thread-new-btn"
              onClick={() => {
                setHistoryOpen(false)
                void createThread(projectId).then((created) => {
                  if (created) void selectThread(created.id)
                })
              }}
            >
              +
            </Button>
          </div>
        </div>
      )}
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
