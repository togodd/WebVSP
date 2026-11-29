import { agent3 } from './api3'
import type { AgentThreadController } from './useAgentThread'
export function ThreadHeader({
  controller,
}: {
  controller: AgentThreadController
}) {
  const {
    connected,
    model,
    projectId,
    l,
    thread,
    threads,
    setError,
    verification,
    reportLink,
    setReportLink,
    usage,
    switchThread,
    newThread,
    renameThread,
    deleteThread,
    resumeRun,
    refreshResources,
    docked,
  } = controller
  return (
    <header className="wb-head">
      {!docked && (
        <span className="wb-title">{l('工程 Agent', 'Engineering agent')}</span>
      )}
      <div className="wb-session-status">
        <span className={`wb-badge ${connected ? 'ok' : 'off'}`}>
          {connected ? l('已连接', 'Connected') : l('未连接', 'Offline')}
        </span>
        {model?.configured && (
          <span className="wb-model" title={model.model}>
            {model.model}
          </span>
        )}
      </div>
      <div className="wb-session-controls">
        <select
          className="wb-thread-select"
          data-testid="wb-thread-select"
          value={thread?.id ?? ''}
          aria-label={l('选择会话', 'Select thread')}
          onChange={(event) => {
            const next = threads.find((item) => item.id === event.target.value)
            if (next) void switchThread(next)
          }}
        >
          {!thread && (
            <option value="">{l('正在打开会话…', 'opening…')}</option>
          )}
          {threads.length === 0 && thread && (
            <option value={thread.id}>{thread.title}</option>
          )}
          {threads.map((item) => (
            <option key={item.id} value={item.id}>
              {item.title} · {item.status}
            </option>
          ))}
        </select>
        <button
          className="wb-ghost"
          data-testid="wb-new-thread"
          onClick={() => void newThread()}
        >
          {l('新会话', 'New')}
        </button>
        {(thread?.status === 'paused' ||
          thread?.status === 'failed' ||
          thread?.status === 'waiting_browser') && (
          <button
            className="wb-ghost"
            data-testid="wb-resume"
            onClick={() => void resumeRun()}
          >
            {l('继续', 'Resume')}
          </button>
        )}
        <details className="wb-options">
          <summary aria-label={l('会话操作', 'Session actions')}>⋯</summary>
          <div className="wb-options-body">
            {usage && usage.calls > 0 && (
              <span className="wb-badge" data-testid="wb-usage">
                {usage.calls} {l('次调用', 'calls')} ·{' '}
                {(
                  usage.prompt_tokens + usage.completion_tokens
                ).toLocaleString()}{' '}
                tok
              </span>
            )}
            {verification && (
              <span
                className={`wb-badge ${verification.ready ? 'ok' : 'off'}`}
                data-testid="wb-verifier"
              >
                {verification.ready
                  ? l('已验证', 'verified')
                  : `${l('未验证', 'unverified')} ${verification.items.filter((item) => item.status !== 'pass').length}`}
              </span>
            )}
            <button
              className="wb-ghost"
              data-testid="wb-report"
              onClick={async () => {
                if (!projectId) return
                try {
                  const result = await agent3.report(projectId)
                  setReportLink(`/api/artifacts/${result.html_artifact_id}/raw`)
                } catch (caught) {
                  setError(String(caught))
                }
              }}
            >
              {l('生成报告', 'Report')}
            </button>
            {reportLink && (
              <a
                className="wb-link"
                data-testid="wb-report-link"
                href={reportLink}
                target="_blank"
                rel="noreferrer"
              >
                {l('打开报告', 'Open report')}
              </a>
            )}
            <button
              className="wb-ghost"
              data-testid="wb-rename-thread"
              onClick={() => void renameThread()}
            >
              {l('改名', 'Rename')}
            </button>
            <button
              className="wb-ghost"
              data-testid="wb-delete-thread"
              onClick={() => void deleteThread()}
            >
              {l('删除会话', 'Delete')}
            </button>
            <button
              className="wb-ghost"
              onClick={() => void refreshResources()}
            >
              {l('刷新资源', 'Refresh')}
            </button>
          </div>
        </details>
      </div>
    </header>
  )
}
