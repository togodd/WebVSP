import { ActivityPanel } from './ActivityPanel'
import { agent3 } from './api3'
import { ChatPanel } from './ChatPanel'
import { ResourcePanel } from './ResourcePanel'
import { ThreadHeader } from './ThreadHeader'
import { useAgentThread } from './useAgentThread'
import './workbench.css'
export function AgentWorkbench({
  docked = false,
  onApprovalCount,
  onWorkspace,
}: {
  docked?: boolean
  onApprovalCount?: (count: number) => void
  onWorkspace?: () => void
}) {
  const controller = useAgentThread({ docked, onApprovalCount })
  const {
    projectId,
    l,
    view,
    setView,
    setSources,
    removeSource,
    setRemoveSource,
    fileRef,
    attachRef,
    onFileChosen,
    onAttachChosen,
  } = controller
  if (!docked) return null
  return (
    <section
      className={`wb${docked ? ' wb-docked' : ''}`}
      data-testid="agent-drawer"
      aria-label={l('工程 Agent', 'Engineering agent')}
    >
      <input
        ref={fileRef}
        type="file"
        hidden
        accept=".pdf,.md,.markdown,.txt,.rst,.csv,.zip"
        aria-hidden="true"
        onChange={(event) => void onFileChosen(event.target.files?.[0])}
      />
      <input
        ref={attachRef}
        type="file"
        hidden
        multiple
        accept="image/*,.pdf,.txt,.md,.csv"
        aria-hidden="true"
        onChange={(event) => void onAttachChosen(event.target.files)}
      />
      <ThreadHeader controller={controller} />

      <div
        className="wb-nav"
        role="tablist"
        aria-label={l('工作台导航', 'Workbench views')}
      >
        {(
          [
            ['chat', l('对话', 'Chat')],
            ['resources', l('资源', 'Resources')],
            ['activity', l('活动', 'Activity')],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            role="tab"
            aria-selected={view === id}
            className={view === id ? 'is-active' : ''}
            data-testid={`wb-nav-${id}`}
            onClick={() => setView(id)}
          >
            {label}
          </button>
        ))}
      </div>

      {view === 'chat' && (
        <ChatPanel controller={controller} onWorkspace={onWorkspace} />
      )}

      {view === 'resources' && <ResourcePanel controller={controller} />}

      {view === 'activity' && <ActivityPanel controller={controller} />}

      {removeSource && (
        <div
          className="wb-modal-backdrop"
          onPointerDown={() => setRemoveSource(null)}
        >
          <div
            className="wb-modal"
            role="dialog"
            aria-modal="true"
            aria-label={l('移除资料', 'Remove source')}
            onPointerDown={(event) => event.stopPropagation()}
          >
            <h3>{l('移除知识库资料？', 'Remove this source?')}</h3>
            <p>
              {removeSource.project_id === 'reference'
                ? l(
                    '这是参考库资料：移除后所有项目都无法再检索它。',
                    'Reference library source: removing it hides it from every project.',
                  )
                : l(
                    '移除后，这个文件不会再出现在检索结果里。',
                    'It will no longer appear in search results.',
                  )}
            </p>
            <p className="wb-upload-file">
              {String(removeSource.path).split('/').pop()}
            </p>
            <div className="wb-actions">
              <button
                className="wb-ghost"
                onClick={() => setRemoveSource(null)}
              >
                {l('保留资料', 'Keep')}
              </button>
              <button
                className="wb-primary"
                onClick={async () => {
                  await agent3.removeSource(removeSource.id)
                  setRemoveSource(null)
                  if (projectId)
                    setSources(await agent3.sources(projectId).catch(() => []))
                }}
              >
                {l('移除资料', 'Remove')}
              </button>
            </div>
          </div>
        </div>
      )}
    </section>
  )
}
