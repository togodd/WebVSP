import { Fragment, useLayoutEffect, useRef } from 'react'
import { InlineToolCall } from './InlineToolCall'
import { formatTokens, statusText } from './presentation'
import { ReplyEvent } from './ReplyEvent'
import { MarkdownMessage } from './MarkdownMessage'
import { TaskProgress } from './TaskProgress'
import { collectTurnDeliverable } from './delivery'
import { CollapsedToolGroup } from './CollapsedToolGroup'
import { groupReplyParts } from './toolTrail'
import { TurnDeliverableCard } from './TurnDeliverableCard'
import { useStore } from '../../store'
import { selectionMetrics } from '../../viewport/selectionHud'
import { CadIcon } from '../../components/CadIcon'
import { ComposerPlusMenu } from './ComposerPlusMenu'
import { useSelectedGeometry } from './useSelectedGeometry'
import { workbenchStarters } from './starters'
import { LiveContextStrip } from './LiveContextStrip'
import { recoveryFromParts, recoveryFromRequest, type Recovery } from './recovery'
import { ErrorRecoveryCard } from './ErrorRecoveryCard'
import type { AgentThreadController } from './useAgentThread'
import { ReasoningSwitch } from './ReasoningSwitch'
import { useReasoning } from './reasoning'
import { useAgent } from '../store'
import { reconnectAgentBridge } from '../bridge'
export function ChatPanel({
  controller,
  onWorkspace,
}: {
  controller: AgentThreadController
  onWorkspace?: () => void
}) {
  const {
    model,
    projectId,
    l,
    thread,
    transcript,
    streamingDraft,
    draft,
    setDraft,
    error,
    sendError,
    setView,
    setSettingsTab,
    connected,
    newThread,
    attachments,
    setAttachments,
    atBottom,
    setAtBottom,
    streamRef,
    stopping,
    pendingUser,
    sending,
    pendingVisible,
    cursorFor,
    resumeRun,
    stopRunWithMode,
    stopRun,
    send,
    running,
    dockableTask,
    statusKey,
    turns,
    steps,
    totalTokens,
  } = controller
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const lastScrollTop = useRef(0)
  useLayoutEffect(() => {
    if (!streamingDraft || !atBottom) return
    const stream = streamRef.current
    if (!stream) return
    lastScrollTop.current = stream.scrollTop
    const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    stream.scrollTo({ top: stream.scrollHeight, behavior: reduceMotion ? 'instant' : 'smooth' })
  }, [streamingDraft, atBottom, streamRef])
  const openProvider = () => { setSettingsTab('llm'); setView('settings') }
  const openActivity = () => setView('trace')
  const handleRecovery = ({ action, suggestion }: Recovery) => {
    if (action === 'provider') return openProvider()
    if (action === 'activity') return openActivity()
    if (action === 'reconnect') {
      reconnectAgentBridge()
      void useAgent.getState().connect()
      return
    }
    if (action === 'standard') useReasoning.getState().setEffort('low')
    if (suggestion) {
      setDraft(current => current.includes(suggestion) ? current
        : [current.trimEnd(), suggestion].filter(Boolean).join('\n\n'))
      inputRef.current?.focus()
    }
  }
  const sendRecovery = error ? recoveryFromRequest(sendError, l) : undefined
  const mention = (name: string) => {
    setDraft(current => current.trim() ? `${current.trimEnd()} ${name}` : name)
    inputRef.current?.focus()
  }
  const starterGeometryCount = useStore(state => state.tree?.geoms.length ?? 0)
  const { selected: starterSelection, dimensions } = useSelectedGeometry()
  const starters = workbenchStarters({
    geometryCount: starterGeometryCount,
    selected: starterSelection
      ? { id: starterSelection.id, name: starterSelection.name, type: starterSelection.type }
      : undefined,
    l,
  })
  return (
    <>
      <div
        className="wb-stream"
        data-testid="wb-stream"
        ref={streamRef}
        onScroll={(event) => {
          const element = event.currentTarget
          const movingTowardBottom = element.scrollTop >= lastScrollTop.current
          lastScrollTop.current = element.scrollTop
          setAtBottom(element.scrollHeight - element.scrollTop - element.clientHeight < 40 ||
            Boolean(atBottom && streamingDraft && movingTowardBottom))
        }}
      >
        {!transcript.length && !pendingVisible && !streamingDraft && (
          <div className="wb-starters" data-testid="wb-starters">
            <div className="wb-starter-logo"><CadIcon name="cube" size={34} /><b>WebVSP Agent</b></div>
            {starterSelection && <code className="wb-starter-selection">
              {[starterSelection.name, ...selectionMetrics(starterSelection.type, dimensions, l)
                .map(metric => `${metric.label}=${metric.value}`)].join(' · ')}
            </code>}
            <div className="wb-starter-grid">
              {starters.map((starter, index) => <button type="button" key={starter.id}
                className={index === 0 && starterGeometryCount > 0 ? 'is-priority' : ''}
                onClick={() => { setDraft(starter.prompt); inputRef.current?.focus() }}>
                <CadIcon name={starter.icon} /><span>{starter.label}</span>
              </button>)}
            </div>
          </div>
        )}
        {transcript.map((entry) => {
          if (entry.kind === 'user') {
            const message = String(entry.event.payload.text ?? '')
            return (
              <div key={entry.key} className="wb-msg user">
                {message}
              </div>
            )
          }
          const deliverable = collectTurnDeliverable(entry.parts.filter(part => part.kind === 'tool'))
          const displayParts = groupReplyParts(entry.parts)
          const recovery = recoveryFromParts(entry.parts, l)
          return (
            <article
              key={entry.key}
              className="wb-reply"
              aria-label={l('Agent 回复', 'Agent reply')}
            >
              {displayParts.map((part) =>
                part.kind === 'light' ? (
                  <CollapsedToolGroup
                    key={`light-${part.records[0]?.call?.seq ?? part.records[0]?.result?.seq}`}
                    records={part.records}
                    ended={
                      entry.ended ||
                      (thread?.status === 'idle' &&
                        thread.last_seq === cursorFor(thread.id))
                    }
                    l={l}
                    projectId={projectId}
                    onWorkspace={onWorkspace}
                    onOpen={() => setView('trace')}
                  />
                ) : part.kind === 'tool' ? (
                  <InlineToolCall
                    key={part.record.call?.seq ?? part.record.result?.seq}
                    record={part.record}
                    ended={
                      entry.ended ||
                      (thread?.status === 'idle' &&
                        thread.last_seq === cursorFor(thread.id))
                    }
                    l={l}
                    projectId={projectId}
                    onWorkspace={onWorkspace}
                    onOpen={() => setView('trace')}
                  />
                ) : (
                  <Fragment key={part.event.seq}>
                    {(part.event.type !== 'error' || !recovery) && <ReplyEvent event={part.event} controller={controller} />}
                  </Fragment>
                ),
              )}
              {projectId && deliverable && <TurnDeliverableCard deliverable={deliverable} projectId={projectId} onWorkspace={onWorkspace} />}
              {recovery && <ErrorRecoveryCard recovery={recovery} l={l}
                onActivity={openActivity} onAction={handleRecovery} />}
            </article>
          )
        })}
        {pendingVisible && (
          <div className="wb-msg user is-pending" aria-busy="true">
            {pendingUser?.text}
          </div>
        )}
        {streamingDraft && (streamingDraft.text || streamingDraft.reasoning) && (
          <article className="wb-reply wb-streaming-draft" data-testid="wb-streaming-draft"
            aria-label={l('回复生成中', 'Streaming reply')} aria-busy="true">
            {streamingDraft.reasoning && <details>
              <summary className="wb-inline-summary"><span className="wb-disclosure" aria-hidden="true" />
                {l('思考中', 'Thinking')}
              </summary>
              <div className="wb-streaming-reasoning">{streamingDraft.reasoning}</div>
            </details>}
            {streamingDraft.text && <div className="wb-streaming-text">
              <MarkdownMessage content={streamingDraft.text} />
              <span className="wb-streaming-cursor" aria-hidden="true" />
            </div>}
          </article>
        )}
        {!atBottom && (
          <button
            className="wb-jump"
            onClick={() => {
              setAtBottom(true)
              const element = streamRef.current
              if (element) element.scrollTop = element.scrollHeight
            }}
          >
            {l('跳到最新消息', 'Jump to latest')}
          </button>
        )}
      </div>
      {sendRecovery ? <ErrorRecoveryCard recovery={sendRecovery} l={l} onActivity={openActivity} onAction={handleRecovery} />
        : connected && error && <div className="wb-error">{l('操作失败', 'Action failed')}</div>}
      {dockableTask && dockableTask.stages.length > 0 && (
        <div className="wb-todo-dock wb-docked-task" data-testid="wb-todo-dock">
          <TaskProgress
            compact
            task={dockableTask}
            l={l}
            onPause={() => void stopRunWithMode('pause')}
            onStop={() => void stopRunWithMode('stop')}
          />
        </div>
      )}
      <footer className="wb-composer">
        {thread && ['paused', 'failed', 'waiting_browser'].includes(thread.status) && !running && (
          <div className="wb-resume-bar">
            <span>{l('本轮已暂停', 'Turn paused')}</span>
            <button type="button" className="wb-primary" data-testid="wb-resume" onClick={() => void resumeRun()}>
              {l('继续', 'Resume')}
            </button>
            <button type="button" className="wb-ghost" onClick={() => void newThread()}>
              {l('新会话', 'New thread')}
            </button>
          </div>
        )}
        <LiveContextStrip onMention={mention} />
        <div className="wb-composer-card">
          {attachments.length > 0 && (
            <div className="wb-compose-attachment">
              {attachments.map((attachment) => (
                <span
                  key={attachment.attachment_id}
                  className="wb-compose-chip"
                  title={attachment.content_type}
                >
                  <CadIcon name="file" />
                  {attachment.name}
                  <button
                    type="button"
                    className="wb-chip-remove"
                    aria-label={l(
                      `移除附件 ${attachment.name}`,
                      `Remove ${attachment.name}`,
                    )}
                    onClick={() =>
                      setAttachments((current) =>
                        current.filter(
                          (item) =>
                            item.attachment_id !== attachment.attachment_id,
                        ),
                      )
                    }
                  >
                    <CadIcon name="close" />
                  </button>
                </span>
              ))}
            </div>
          )}
          <textarea
            ref={inputRef}
            className="wb-compose-input"
            data-testid="agent-input"
            value={draft}
            aria-label={l('Agent 消息', 'Message to agent')}
            placeholder={l(
              '输入设计任务或问题…',
              'Ask or describe a design task…',
            )}
            onChange={(event) => setDraft(event.target.value)}
            onKeyDown={(event) => {
              if (
                event.key === 'Enter' &&
                !event.shiftKey &&
                !event.nativeEvent.isComposing
              ) {
                event.preventDefault()
                if (!running) void send()
              }
            }}
          />
          <div className="wb-compose-actions">
            <ComposerPlusMenu controller={controller} selection={starterSelection?.name} insert={mention} />
            <span className="wb-compose-spacer" aria-hidden="true" />
            <ReasoningSwitch l={l} compact />
            <button type="button" className="wb-meta-model" onClick={openProvider}
              title={l('打开模型设置', 'Open model settings')}>{model?.model ?? l('模型', 'Model')}</button>
            <button
              type="button"
              className={`wb-send${running ? ' is-running' : ''}`}
              data-testid="agent-send"
              aria-label={
                running
                  ? stopping
                    ? l('正在停止', 'Stopping')
                    : l('停止本轮', 'Stop this turn')
                  : l('发送', 'Send')
              }
              title={
                running
                  ? l('停止本轮', 'Stop this turn')
                  : l('发送（Enter）', 'Send (Enter)')
              }
              disabled={
                running ? stopping || sending.current : !thread || !draft.trim()
              }
              onClick={() => void (running ? stopRun() : send())}
            >
              <CadIcon name={running ? 'stop' : 'send'} />
            </button>
          </div>
          {(running || turns > 0) && (
            <div className="wb-compose-meta" data-testid="composer-meta">
              <span className={`wb-meta-status s-${statusKey}`} data-testid="composer-status">
                {l(...statusText(statusKey))}
              </span>
              {turns > 0 && <span>{l(`${turns} 轮`, `${turns} turns`)}</span>}
              {steps > 0 && <span>{l(`${steps} 工具调用`, `${steps} tool calls`)}</span>}
              {totalTokens > 0 && <span data-testid="wb-session-tokens">{formatTokens(totalTokens)}</span>}
            </div>
          )}
        </div>
      </footer>
    </>
  )
}
