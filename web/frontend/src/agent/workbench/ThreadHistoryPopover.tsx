import { useEffect, useRef, useState } from 'react'
import { agent3, type A3Thread } from './api3'
import { CadIcon } from '../../components/CadIcon'
import type { AgentThreadController } from './useAgentThread'

function dateGroup(value: string | undefined, now: Date) {
  const date = value ? new Date(value) : undefined
  if (!date) return 2
  if (date.toDateString() === now.toDateString()) return 0
  const cutoff = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 6)
  return date >= cutoff ? 1 : 2
}

export function ThreadHistoryPopover({ controller }: { controller: AgentThreadController }) {
  const { l, thread, threads, switchThread, renameThread, deleteThread, connected,
    projectId, reportLink, setReportLink } = controller
  const [open, setOpen] = useState(false)
  const [now, setNow] = useState(() => new Date())
  const [query, setQuery] = useState('')
  const [editing, setEditing] = useState<A3Thread | null>(null)
  const [title, setTitle] = useState('')
  const [notice, setNotice] = useState('')
  const [reporting, setReporting] = useState(false)
  const wrapper = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const search = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (!open) return
    search.current?.focus()
    const dismiss = (event: PointerEvent) => {
      if (!wrapper.current?.contains(event.target as Node)) setOpen(false)
    }
    document.addEventListener('pointerdown', dismiss)
    return () => document.removeEventListener('pointerdown', dismiss)
  }, [open])
  const close = () => { setOpen(false); trigger.current?.focus() }
  const visible = threads.filter(item => item.title.toLocaleLowerCase().includes(query.trim().toLocaleLowerCase()))
  return <div className="wb-thread-history" ref={wrapper} onKeyDown={event => {
    if (open && event.key === 'Escape') { event.stopPropagation(); close() }
  }}>
    <button type="button" ref={trigger} className="wb-thread-picker" data-testid="wb-thread-picker"
      aria-haspopup="dialog" aria-expanded={open} title={thread?.title}
      onClick={() => {
        if (open) { close(); return }
        setNow(new Date()); setQuery(''); setEditing(null); setNotice(''); setOpen(true)
      }}>
      <span className="wb-thread-dot" data-state={!connected || thread?.status === 'failed' ? 'offline'
        : !thread || !['idle', 'completed'].includes(thread.status) ? 'busy' : 'ready'} />
      <span>{thread?.title ?? l('会话', 'Thread')}</span><CadIcon name="chevron" />
    </button>
    {open && <div role="dialog" aria-label={l('会话历史', 'Thread history')} className="wb-thread-popover"
      data-testid="wb-thread-history">
      <label className="wb-thread-search"><CadIcon name="search" /><input ref={search} type="search" value={query}
        aria-label={l('搜索会话', 'Search threads')} placeholder={l('搜索会话', 'Search threads')}
        onChange={event => setQuery(event.target.value)} /></label>
      <div className="wb-thread-results">
        {[l('今天', 'Today'), l('近 7 天', 'Last 7 days'), l('更早', 'Earlier')].map((label, index) => {
          const items = visible.filter(item => dateGroup(item.updated_at, now) === index)
          return items.length > 0 && <section key={label}><h3>{label}</h3>{items.map(item =>
            <div className="wb-thread-row" data-active={item.id === thread?.id} key={item.id}>
              {editing?.id === item.id ? <form onSubmit={event => {
                event.preventDefault()
                void renameThread(item, title).then(() => setEditing(null)).catch(() => setNotice(l('改名失败', 'Rename failed')))
              }}>
                <input aria-label={l('会话名称', 'Thread name')} autoFocus maxLength={120} value={title}
                  onChange={event => setTitle(event.target.value)} />
                <button type="submit" className="wb-ghost" disabled={!title.trim()}>{l('保存', 'Save')}</button>
              </form> : <>
                <button type="button" className="wb-thread-choice" onClick={() => { close(); void switchThread(item) }}>{item.title}</button>
                <div className="wb-thread-tools">
                  <button type="button" className="wb-icon" title={l('改名', 'Rename')} aria-label={l('改名', 'Rename')}
                    onClick={() => { setTitle(item.title); setEditing(item) }}><CadIcon name="edit" /></button>
                  <button type="button" className="wb-icon" title={l('删除会话', 'Delete thread')} aria-label={l('删除会话', 'Delete thread')}
                    onClick={() => { close(); void deleteThread(item) }}><CadIcon name="trash" /></button>
                </div>
              </>}
            </div>)}</section>
        })}
        {!visible.length && <p className="wb-empty">{l('暂无会话', 'No threads')}</p>}
      </div>
      <div className="wb-thread-footer">
        <button type="button" className="wb-ghost" data-testid="wb-report" disabled={!projectId || reporting}
          onClick={() => {
            if (!projectId) return
            setReporting(true)
            void agent3.report(projectId).then(result => setReportLink(`/api/artifacts/${result.html_artifact_id}/raw`))
              .catch(() => setNotice(l('报告生成失败', 'Report failed'))).finally(() => setReporting(false))
          }}><CadIcon name="file" />{reporting ? l('生成中…', 'Generating…') : l('生成报告', 'Report')}</button>
        {reportLink && <a className="wb-link" data-testid="wb-report-link" href={reportLink} target="_blank" rel="noreferrer">{l('打开报告', 'Open report')}</a>}
        {notice && <span role="status">{notice}</span>}
      </div>
    </div>}
  </div>
}
