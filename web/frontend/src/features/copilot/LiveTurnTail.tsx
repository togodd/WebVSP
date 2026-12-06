/**
 * Isolated Live Streaming Tail:
 * Subscribes directly to high-frequency `streaming` (20Hz delta) & `activeToolsById`
 * so historical turns NEVER re-render during token generation.
 */
import { useState } from 'react'
import { solverProgressText } from '../../agent/workbench/solverProgress'
import { useAgentStore } from '../../domain/agent/agentStore'
import { describeTool } from '../../domain/projection/projectConversationTurns'
import { useLocale } from '../../i18n'
import { MarkdownView } from './MarkdownView'
import { ElapsedTimer } from './TurnProcessTimeline'

export function LiveTurnTail({ hasActiveTurnSteps }: { hasActiveTurnSteps: boolean }) {
  const zh = useLocale((s) => s.locale === 'zh')
  const streaming = useAgentStore((s) => s.streaming)
  const runActive = useAgentStore((s) => s.runActive)
  const stopping = useAgentStore((s) => s.stopping)
  const activeToolsById = useAgentStore((s) => s.activeToolsById)
  const [thinkOpen, setThinkOpen] = useState(true)
  const l = (cn: string, en: string) => (zh ? cn : en)

  const activeTools = Object.values(activeToolsById)
  const hasReasoning = Boolean(streaming?.reasoning?.trim())
  const hasText = Boolean(streaming?.text?.trim())

  if (!runActive && !hasReasoning && !hasText) return null

  return (
    <div className="live-tail" data-testid="live-turn-tail">
      {/* Live reasoning stream */}
      {hasReasoning && streaming && (
        <div className="proc-disclosure status-running is-open">
          <button
            type="button"
            className="proc-header"
            aria-expanded={thinkOpen}
            onClick={() => setThinkOpen((v) => !v)}
          >
            <span className="proc-header-left">
              <span className="proc-spinner" aria-hidden="true" />
              <span className="proc-header-label">
                {stopping
                  ? zh
                    ? '正在安全中止…'
                    : 'Stopping safely…'
                  : zh
                    ? '正在深度思考…'
                    : 'Thinking…'}
              </span>
            </span>
            <ElapsedTimer startedAt={streaming.reasoningStartedAt ?? streaming.startedAt} />
          </button>
          {thinkOpen && (
            <div className="proc-rail">
              <div className="proc-think-body is-live">{streaming.reasoning}</div>
            </div>
          )}
        </div>
      )}

      {/* Initial waiting / stopping pill when no steps or text have arrived yet */}
      {runActive && !hasReasoning && !hasText && !hasActiveTurnSteps && activeTools.length === 0 && (
        <div className="live-status-row">
          <span className="proc-spinner" aria-hidden="true" />
          <span>
            {stopping
              ? zh
                ? '正在安全中止当前执行…'
                : 'Stopping execution…'
              : zh
                ? '正在思考并规划下一步工程操作…'
                : 'Thinking & planning next step…'}
          </span>
        </div>
      )}

      {/* Concurrent active tools telemetry summary when not yet rendered inside a turn */}
      {runActive && !hasActiveTurnSteps && activeTools.length > 0 && (
        <div className="proc-disclosure status-running is-open">
          <div className="proc-rail">
            {activeTools.map((tool) => {
              const meta = describeTool(tool.tool, zh)
              const solverLine = tool.solver ? solverProgressText(tool.solver, l) : tool.detail
              return (
                <div key={tool.callId} className="proc-step is-tool status-running">
                  <div className="proc-step-head">
                    <span className="proc-spinner" aria-hidden="true" />
                    <span className="proc-step-title">{meta.title}</span>
                    <span className="proc-step-right">
                      <ElapsedTimer startedAt={tool.startedAt} />
                    </span>
                  </div>
                  {solverLine && <div className="proc-live-sub"><div className="proc-live-text">{solverLine}</div></div>}
                </div>
              )
            })}
          </div>
        </div>
      )}

      {/* Live streaming final answer Markdown */}
      {hasText && streaming && (
        <div className="msg-assistant msg-assistant-streaming">
          <MarkdownView text={streaming.text} />
        </div>
      )}
    </div>
  )
}
