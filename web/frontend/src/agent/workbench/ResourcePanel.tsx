import { agent3 } from './api3'
import { ProviderSettings } from './ProviderSettings'
import type { AgentThreadController } from './useAgentThread'
export function ResourcePanel({
  controller,
}: {
  controller: AgentThreadController
}) {
  const {
    projectId,
    l,
    setError,
    resourceTab,
    setResourceTab,
    resource,
    setResource,
    query,
    setQuery,
    sources,
    embedder,
    setRemoveSource,
    refreshResources,
    pickFile,
  } = controller
  return (
    <>
      <div
        className="wb-resnav"
        role="tablist"
        aria-label={l('资源分类', 'Resource types')}
      >
        {(
          [
            ['knowledge', l('知识库', 'Knowledge')],
            ['skills', 'Skills'],
            ['assets', l('几何资产', 'Assets')],
            ['memory', l('记忆', 'Memory')],
            ['provider', l('模型设置', 'Provider')],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            role="tab"
            aria-selected={resourceTab === id}
            className={resourceTab === id ? 'is-active' : ''}
            data-testid={`wb-res-${id}`}
            onClick={() => setResourceTab(id)}
          >
            {label}
          </button>
        ))}
      </div>
      <div className="wb-resource">
        {resourceTab === 'knowledge' && (
          <>
            <div className="wb-upload-row">
              <button
                className="wb-primary"
                data-testid="wb-upload-knowledge"
                onClick={() => pickFile('knowledge')}
              >
                {l('上传资料', 'Upload file')}
              </button>
              <span className="wb-note">
                {l('PDF、Markdown 或 TXT', 'PDF, Markdown or TXT')}
              </span>
            </div>
            <div className="wb-upload-row">
              <span className="wb-note" data-testid="wb-embedder">
                {l('嵌入模型', 'Embedder')}：
                {embedder ? `${embedder.provider} · ${embedder.dim}d` : '—'}
              </span>
              <button
                className="wb-ghost"
                onClick={async () => {
                  if (!projectId) return
                  try {
                    await agent3.reindex(projectId)
                    await refreshResources()
                  } catch (caught) {
                    setError(String(caught))
                  }
                }}
              >
                {l('重建索引', 'Reindex')}
              </button>
            </div>
            <div className="wb-row">
              <input
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                aria-label={l('搜索资料', 'Search knowledge')}
                placeholder={l('搜索资料，例如 Sref…', 'Search, e.g. Sref…')}
              />
              <button
                className="wb-ghost"
                disabled={!query.trim()}
                onClick={async () => {
                  if (!projectId) return
                  try {
                    const result = await agent3.search(projectId, query.trim())
                    setResource((current) => ({
                      ...current,
                      knowledge: result.results,
                    }))
                  } catch (caught) {
                    setError(String(caught))
                  }
                }}
              >
                {l('检索', 'Search')}
              </button>
            </div>
            {resource.knowledge.length > 0 && (
              <ul className="wb-list">
                {resource.knowledge.map((item) => (
                  <li key={item.id ?? item.source_path}>
                    <b>{String(item.source_path).split('/').pop()}</b>
                    {item.page ? (
                      <span className="wb-note"> p.{item.page}</span>
                    ) : null}
                    <p>{String(item.text ?? '').slice(0, 180)}</p>
                  </li>
                ))}
              </ul>
            )}
            <ul className="wb-list">
              {sources.map((item) => (
                <li key={item.id}>
                  <b className="wb-source-name">
                    {String(item.path).split('/').pop()}
                  </b>
                  <div className="wb-source-meta">
                    <span className="wb-note">
                      {l('版本', 'Version')} {item.generation} · {item.status}
                    </span>
                    {item.project_id === 'reference' && (
                      <span className="wb-badge shared">
                        {l('参考库', 'Reference')}
                      </span>
                    )}
                    {item.status === 'active' && (
                      <button
                        className="wb-ghost"
                        onClick={() => setRemoveSource(item)}
                      >
                        {l('移除…', 'Remove…')}
                      </button>
                    )}
                  </div>
                </li>
              ))}
              {!sources.length && (
                <li className="wb-empty">
                  {l(
                    '还没有资料。上传 PDF 或 Markdown 后即可检索。',
                    'No sources yet.',
                  )}
                </li>
              )}
            </ul>
          </>
        )}
        {resourceTab === 'skills' && (
          <>
            <div className="wb-upload-row">
              <button
                className="wb-primary"
                data-testid="wb-upload-skill"
                onClick={() => pickFile('skill')}
              >
                {l('上传 Skill 包', 'Upload Skill')}
              </button>
              <span className="wb-note">
                {l(
                  'zip，包含 SKILL.md，仅 Python',
                  'zip with SKILL.md, Python only',
                )}
              </span>
            </div>
            <ul className="wb-list">
              {resource.skills.map((item) => (
                <li key={item.id}>
                  <b>{item.name}</b>{' '}
                  <span className="wb-note">
                    {item.version} · {item.state} · {item.digest}
                  </span>
                  {item.shared && (
                    <span className="wb-badge shared">
                      {l('参考库', 'Reference')}
                    </span>
                  )}
                  <p>
                    {(item.permissions ?? []).join(', ') ||
                      l('未声明工具', 'no tools declared')}
                  </p>
                  <div className="wb-actions">
                    <button
                      className="wb-ghost"
                      onClick={async () => {
                        if (!projectId) return
                        const result = await agent3.trialSkill(
                          projectId,
                          item.name,
                        )
                        setError(
                          result.passed
                            ? ''
                            : l('夹具未通过', 'fixtures failed'),
                        )
                        await refreshResources()
                      }}
                    >
                      {l('试跑', 'Trial')}
                    </button>
                    <button
                      className="wb-primary"
                      onClick={async () => {
                        if (!projectId) return
                        try {
                          await agent3.enableSkill(projectId, item.name)
                        } catch (caught) {
                          setError(String(caught))
                        }
                        await refreshResources()
                      }}
                    >
                      {l('启用', 'Enable')}
                    </button>
                    <button
                      className="wb-ghost"
                      onClick={async () => {
                        if (!projectId) return
                        await agent3
                          .revokeSkill(projectId, item.name)
                          .catch((caught) => setError(String(caught)))
                        await refreshResources()
                      }}
                    >
                      {l('撤销', 'Revoke')}
                    </button>
                  </div>
                </li>
              ))}
              {!resource.skills.length && (
                <li className="wb-empty">
                  {l('还没有 Skill', 'No skills yet')}
                </li>
              )}
            </ul>
          </>
        )}
        {resourceTab === 'assets' && (
          <>
            <div className="wb-upload-row">
              <button
                className="wb-primary"
                data-testid="wb-upload-asset"
                onClick={() => pickFile('asset')}
              >
                {l('上传几何资产', 'Upload asset')}
              </button>
              <span className="wb-note">
                {l('.vsp3 或 .adb', '.vsp3 or .adb')}
              </span>
            </div>
            <button
              className="wb-ghost"
              onClick={async () => {
                if (!projectId) return
                try {
                  await agent3.assetFromProject(projectId)
                  await refreshResources()
                } catch (caught) {
                  setError(String(caught))
                }
              }}
            >
              {l('登记当前项目几何', 'Register current geometry')}
            </button>
            <ul className="wb-list">
              {resource.assets.map((item) => (
                <li key={item.id}>
                  <b>{item.name}</b>{' '}
                  <span className="wb-note">
                    r{item.revision} · {item.units}
                  </span>
                </li>
              ))}
              {!resource.assets.length && (
                <li className="wb-empty">
                  {l('还没有几何资产', 'No assets yet')}
                </li>
              )}
            </ul>
          </>
        )}
        {resourceTab === 'memory' && (
          <ul className="wb-list">
            {resource.memory.map((item) => (
              <li key={item.id}>
                <b>{item.kind}</b>{' '}
                <span className="wb-note">{item.status}</span>
                <p>{item.text}</p>
                {item.status === 'proposed' && (
                  <div className="wb-actions">
                    <button
                      className="wb-primary"
                      onClick={async () => {
                        await agent3.decideMemory(item.id, true)
                        await refreshResources()
                      }}
                    >
                      {l('记住', 'Keep')}
                    </button>
                    <button
                      className="wb-ghost"
                      onClick={async () => {
                        await agent3.decideMemory(item.id, false)
                        await refreshResources()
                      }}
                    >
                      {l('忽略', 'Drop')}
                    </button>
                  </div>
                )}
                {item.status === 'approved' && (
                  <button
                    className="wb-ghost"
                    onClick={async () => {
                      await agent3.forgetMemory(item.id)
                      await refreshResources()
                    }}
                  >
                    {l('忘记', 'Forget')}
                  </button>
                )}
              </li>
            ))}
            {!resource.memory.length && (
              <li className="wb-empty">{l('还没有记忆', 'No memory yet')}</li>
            )}
          </ul>
        )}
        {resourceTab === 'provider' && (
          <ProviderSettings l={l} projectId={projectId} onError={setError} />
        )}
      </div>
    </>
  )
}
