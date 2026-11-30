import { Fragment } from 'react'
import { InlineToolCall } from './InlineToolCall'
import { formatTokens, statusText } from './presentation'
import { ReplyEvent } from './ReplyEvent'
import { TaskProgress } from './TaskProgress'
import { collectTurnDeliverable } from './delivery'
import { CollapsedToolGroup } from './CollapsedToolGroup'
import { groupReplyParts } from './toolTrail'
import { TurnDeliverableCard } from './TurnDeliverableCard'
import type { AgentThreadController } from './useAgentThread'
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
    events,
    task,
    transcript,
    draft,
    setDraft,
    error,
    setView,
    setResourceTab,
    usage,
    attachments,
    setAttachments,
    attachMenu,
    setAttachMenu,
    atBottom,
    setAtBottom,
    streamRef,
    attachRef,
    attachScope,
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
    contextPercent,
  } = controller
  return (
    <>
      <div
        className="wb-stream"
        data-testid="wb-stream"
        ref={streamRef}
        onScroll={(event) => {
          const element = event.currentTarget
          setAtBottom(
            element.scrollHeight - element.scrollTop - element.clientHeight <
              40,
          )
        }}
      >
        {events.length === 0 && !task && (
          <div className="wb-starters">
            <b>{l('飞行器设计工作台', 'Aircraft design workbench')}</b>
            <p>{l('选择一个起点，补充需求后发送。', 'Choose a starting point, add your requirements, then send.')}</p>
            {[
              ['从需求生成概念机', 'Design from requirements', '帮我从任务需求设计概念机，先检查重量、航程、速度和布局约束。', 'Help design an aircraft from mission requirements; first check mass, range, speed and layout constraints.'],
              ['诊断当前构型', 'Diagnose current model', '检查当前模型及选中部件，诊断重心、静稳定和配平，先核对模型单位。', 'Inspect this model and selection; diagnose CG, static stability and trim. Verify model units first.'],
              ['气动与阻力分解', 'Aerodynamics and drag', '为当前模型计算气动极曲线和阻力分解，说明工况、参考量和适用边界。', 'Compute a polar and drag breakdown for this model; state conditions, references and limits.'],
              ['参数约束优化', 'Constrained optimization', '帮我优化当前构型，先确认目标、可变参数、约束和求解预算。', 'Optimize this design; first establish objective, variables, constraints and solve budget.'],
              ['翼型与 CAD 导出', 'Airfoil and CAD export', '帮我替换翼型并导出 CAD，先确认翼型来源、目标部件和导出格式。', 'Replace an airfoil and export CAD; confirm the profile source, target component and format.'],
            ].map(([cn,en,promptCn,promptEn]) => <button type="button" key={en} onClick={() => setDraft(l(promptCn,promptEn))}>{l(cn,en)}<span aria-hidden="true">↗</span></button>)}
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
                    onOpen={() => setView('activity')}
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
                    onOpen={() => setView('activity')}
                  />
                ) : (
                  <Fragment key={part.event.seq}>
                    {<ReplyEvent event={part.event} controller={controller} />}
                  </Fragment>
                ),
              )}
              {projectId && deliverable && <TurnDeliverableCard deliverable={deliverable} projectId={projectId} />}
            </article>
          )
        })}
        {pendingVisible && (
          <div className="wb-msg user is-pending" aria-busy="true">
            {pendingUser?.text}
          </div>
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
      {error && <div className="wb-error">{error}</div>}
      {dockableTask && (
        <div className="wb-todo-dock" data-testid="wb-todo-dock">
          <TaskProgress
            compact
            task={dockableTask}
            l={l}
            onPause={() => void stopRunWithMode('pause')}
            onResume={() => void resumeRun()}
            onStop={() => void stopRunWithMode('stop')}
          />
        </div>
      )}
      <footer className="wb-composer">
        <div className="wb-composer-card">
          {attachments.length > 0 && (
            <div className="wb-compose-attachment">
              {attachments.map((attachment) => (
                <span
                  key={attachment.attachment_id}
                  className="wb-compose-chip"
                  title={attachment.content_type}
                >
                  {attachment.kind === 'image' ? '◉ ' : ''}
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
                    ×
                  </button>
                </span>
              ))}
            </div>
          )}
          <textarea
            className="wb-compose-input"
            data-testid="agent-input"
            value={draft}
            aria-label={l('Agent 消息', 'Message to agent')}
            placeholder={l(
              '继续告诉 Agent 做什么，Enter 发送，Shift+Enter 换行…',
              'Tell the agent what to do next. Enter sends, Shift+Enter adds a line.',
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
            <div className="wb-attach">
              <button
                type="button"
                className="wb-attach-button"
                aria-label={l('添加附件', 'Add attachment')}
                title={l('附件或加入知识库', 'Attach or add to knowledge')}
                aria-expanded={attachMenu}
                onClick={() => setAttachMenu((value) => !value)}
              >
                <svg
                  viewBox="0 0 20 20"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.5"
                  strokeLinecap="round"
                  aria-hidden="true"
                >
                  <path d="M10 4v12M4 10h12" />
                </svg>
              </button>
              {attachMenu && (
                <div className="wb-attach-menu" role="menu">
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      attachScope.current = 'session'
                      setAttachMenu(false)
                      attachRef.current?.click()
                    }}
                  >
                    {l('仅当前会话', 'This session only')}
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={() => {
                      attachScope.current = 'knowledge'
                      setAttachMenu(false)
                      attachRef.current?.click()
                    }}
                  >
                    {l('加入知识库', 'Add to knowledge')}
                  </button>
                </div>
              )}
            </div>
            <span className="wb-compose-hint">
              {l('附件或加入知识库', 'Attach or add to knowledge')}
            </span>
            <span className="wb-compose-spacer" aria-hidden="true" />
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
              {running ? (
                <span className="wb-send-stop" aria-hidden="true" />
              ) : (
                <svg
                  viewBox="0 0 20 20"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="1.8"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d="M10 15V5m0 0-4 4m4-4 4 4" />
                </svg>
              )}
            </button>
          </div>
          <div className="wb-compose-meta" data-testid="composer-meta">
            <span
              className={`wb-meta-status s-${statusKey}`}
              data-testid="composer-status"
            >
              ● {l(...statusText(statusKey))}
            </span>
            <span className="wb-meta-item">
              {l(`${turns} 轮`, `${turns} turns`)}
            </span>
            <span className="wb-meta-item">
              {l(`${steps} 工具调用`, `${steps} tool calls`)}
            </span>
            <span className="wb-meta-item">{formatTokens(totalTokens)}</span>
            {usage?.latency_p50_ms != null && (
              <span className="wb-meta-item">
                P50 {Math.round(usage.latency_p50_ms)} ms
              </span>
            )}
            {contextPercent != null && (
              <span className="wb-meta-item">
                {l('上下文', 'Context')} {contextPercent}%
              </span>
            )}
            <span className="wb-compose-spacer" aria-hidden="true" />
            <button
              type="button"
              className="wb-meta-model"
              onClick={() => {
                setView('resources')
                setResourceTab('provider')
              }}
              title={l('打开模型设置', 'Open model settings')}
            >
              {model?.model ?? l('模型设置', 'Model')}
            </button>
          </div>
        </div>
      </footer>
    </>
  )
}
