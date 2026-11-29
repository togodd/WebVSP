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
    upload,
    setUpload,
    removeSource,
    setRemoveSource,
    fileRef,
    attachRef,
    startUpload,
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

      {upload && (
        <div
          className="wb-modal-backdrop"
          onPointerDown={() => upload.phase !== 'uploading' && setUpload(null)}
        >
          <div
            className="wb-modal"
            role="dialog"
            aria-modal="true"
            aria-label={l('上传资源', 'Upload resource')}
            onPointerDown={(event) => event.stopPropagation()}
          >
            <h3>
              {upload.kind === 'knowledge'
                ? l('上传知识库资料', 'Upload knowledge')
                : upload.kind === 'skill'
                  ? l('上传 Skill 包', 'Upload Skill')
                  : l('上传几何资产', 'Upload asset')}
            </h3>
            <p className="wb-upload-file">{upload.file.name}</p>
            <p className={`wb-upload-phase ${upload.phase}`} role="status">
              {upload.phase === 'ready' && l('准备上传', 'Ready')}
              {upload.phase === 'uploading' && l('正在上传…', 'Uploading…')}
              {upload.phase === 'done' &&
                l('处理完成，资源已可用', 'Done, resource is ready')}
              {upload.phase === 'failed' && l('上传失败', 'Upload failed')}
            </p>
            {upload.message && <p className="wb-error">{upload.message}</p>}
            <div className="wb-actions">
              {upload.phase === 'ready' && (
                <button
                  className="wb-primary"
                  onClick={() => void startUpload(upload.file, upload.kind)}
                >
                  {l('上传文件', 'Upload')}
                </button>
              )}
              {upload.phase === 'failed' && (
                <button
                  className="wb-primary"
                  onClick={() => void startUpload(upload.file, upload.kind)}
                >
                  {l('重试上传', 'Retry')}
                </button>
              )}
              <button
                className="wb-ghost"
                disabled={upload.phase === 'uploading'}
                onClick={() => setUpload(null)}
              >
                {l('关闭', 'Close')}
              </button>
            </div>
          </div>
        </div>
      )}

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
