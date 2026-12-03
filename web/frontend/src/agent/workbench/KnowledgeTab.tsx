import { useState } from 'react'
import { MarkdownPreviewModal } from '../../components/MarkdownViewer'
import { CadIcon } from '../../components/CadIcon'
import { agent3 } from './api3'
import { fileName } from './resourcePanel'
import type { AgentThreadController } from './useAgentThread'

function Highlight({ text, query }: { text: string; query: string }) {
  const terms = query.trim().split(/\s+/).filter(Boolean)
  if (!terms.length) return <>{text}</>
  const pattern = new RegExp(`(${terms.map((term) => term.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'ig')
  return (
    <>
      {text.split(pattern).map((part, index) =>
        terms.some((term) => part.toLowerCase() === term.toLowerCase())
          ? <mark key={index}>{part}</mark>
          : <span key={index}>{part}</span>,
      )}
    </>
  )
}

export function KnowledgeTab({ controller }: { controller: AgentThreadController }) {
  const {
    projectId,
    l,
    setError,
    resource,
    setResource,
    query,
    setQuery,
    sources,
    setView,
    setSettingsTab,
    setRemoveSource,
    pickFile,
    upload,
  } = controller
  const [reading, setReading] = useState<string>()
  const [preview, setPreview] = useState<Awaited<ReturnType<typeof agent3.sourceContent>>>()
  const previewButton = (item: (typeof sources)[number]) => /\.(?:md|markdown|txt)$/i.test(item.path) && (
    <button type="button" className="wb-ghost" disabled={!!reading} onClick={async () => {
      if (!projectId) return
      setReading(item.id)
      try {
        setPreview(await agent3.sourceContent(projectId, item.id))
      } catch {
        setError(l('资料读取失败', 'Could not read source'))
      } finally {
        setReading(undefined)
      }
    }}>{reading === item.id ? l('加载中…', 'Loading…') : l('查看', 'View')}</button>
  )
  const projectSources = sources.filter((item) => item.project_id !== 'reference')
  const referenceSources = sources.filter((item) => item.project_id === 'reference')
  const search = async () => {
    if (!projectId || !query.trim()) return
    try {
      const result = await agent3.search(projectId, query.trim())
      setResource((current) => ({ ...current, knowledge: result.results }))
    } catch (caught) {
      setError(String(caught))
    }
  }
  return (
    <div className="wb-res-pane" data-testid="knowledge-tab">
      <div className="wb-upload-row">
        <button className="wb-primary" data-testid="wb-upload-knowledge" onClick={() => pickFile('knowledge')}>
          <CadIcon name="plus" /> {l('添加资料', 'Add source')}
        </button>
        <button className="wb-ghost" onClick={() => { setSettingsTab('embedder'); setView('settings') }}>
          {l('索引设置', 'Index settings')}
        </button>
      </div>
      {upload?.kind === 'knowledge' && (
        <p className={`wb-res-upload-status ${upload.phase}`} role="status">
          {upload.phase === 'uploading' && l(`正在上传 ${upload.file.name}…`, `Uploading ${upload.file.name}…`)}
          {upload.phase === 'done' && upload.message}
          {upload.phase === 'failed' && l(`上传失败：${upload.message ?? ''}`, `Upload failed: ${upload.message ?? ''}`)}
        </p>
      )}

      <div className="wb-row wb-search-row">
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          onKeyDown={(event) => { if (event.key === 'Enter') void search() }}
          aria-label={l('搜索资料', 'Search knowledge')}
          placeholder={l('搜索资料…', 'Search sources…')}
        />
        <button className="wb-primary" disabled={!query.trim()} onClick={() => void search()}>
          {l('检索', 'Search')}
        </button>
        {resource.knowledge.length > 0 && (
          <button className="wb-ghost" onClick={() => {
            setQuery('')
            setResource((current) => ({ ...current, knowledge: [] }))
          }}>
            {l('清空', 'Clear')}
          </button>
        )}
      </div>
      {resource.knowledge.length > 0 && (
        <div className="wb-search-results">
          <div className="wb-res-section-head">
            <b>{l('检索结果', 'Search results')}</b>
            <span className="wb-note">{resource.knowledge.length} {l('条命中', 'hits')}</span>
          </div>
          <ul className="wb-list">
            {resource.knowledge.map((item) => (
              <li key={item.id ?? item.source_path}>
                <b>{fileName(String(item.source_path))}</b>
                {item.page ? <span className="wb-note"> · p.{item.page}</span> : null}
                <p><Highlight text={String(item.text ?? '').slice(0, 220)} query={query} /></p>
              </li>
            ))}
          </ul>
        </div>
      )}

      <section className="wb-res-section" data-testid="knowledge-project-sources">
        <div className="wb-res-section-head">
          <b>{l('本项目资料', 'Project sources')}</b>
          <span className="wb-note">{projectSources.length}</span>
        </div>
        <ul className="wb-list">
          {projectSources.map((item) => (
            <li key={item.id}>
              <b className="wb-source-name">{fileName(item.path)}</b>
              <div className="wb-source-meta">
                <span className="wb-note">{l('版本', 'Version')} {item.generation}</span>
                {previewButton(item)}
                <button className="wb-ghost" onClick={() => setRemoveSource(item)}>
                  {l('移除', 'Remove')}
                </button>
              </div>
            </li>
          ))}
          {!projectSources.length && (
            <li className="wb-empty">
              {l('暂无资料', 'No sources')}
            </li>
          )}
        </ul>
      </section>

      {referenceSources.length > 0 && (
        <section className="wb-res-section" data-testid="knowledge-reference-sources">
          <div className="wb-res-section-head">
            <b>{l('系统参考库', 'System reference library')}</b>
            <span className="wb-badge locked"><CadIcon name="lock" />{l('只读', 'Read-only')}</span>
          </div>
          <ul className="wb-list">
            {referenceSources.map((item) => (
              <li key={item.id}>
                <b className="wb-source-name">{fileName(item.path)}</b>
                <div className="wb-source-meta">
                  <span className="wb-note">{l('版本', 'Version')} {item.generation}</span>
                  <span className="wb-badge locked"><CadIcon name="lock" />{l('只读', 'Read-only')}</span>
                  {previewButton(item)}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      {preview && <MarkdownPreviewModal title={preview.name} content={preview.body}
        plainText={preview.name.toLowerCase().endsWith('.txt')}
        subtitle={preview.truncated ? l('预览前 64 KB', 'First 64 KB') : undefined} onClose={() => setPreview(undefined)} />}
    </div>
  )
}
