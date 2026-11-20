// Agent 3.0 workbench: one durable conversation, streamed events, real tools.
// Replaces the mode-based drawer; the event stream is the primary surface.
import { useCallback, useEffect, useRef, useState } from 'react'
import { useAgent } from '../store'
import { useLocale } from '../../i18n'
import { agent3, type A3Event, type A3Thread } from './api3'
import './workbench.css'

const THREAD_KEY = 'webvsp.agent3.thread'

const fmtArgs = (args: Record<string, unknown>) =>
  Object.entries(args)
    .filter(([key]) => !key.startsWith('__'))
    .map(([key, value]) => `${key}=${typeof value === 'string' ? value : JSON.stringify(value)}`)
    .join(' · ')

function ToolCard({ event, onOpen }: { event: A3Event; onOpen: () => void }) {
  const [open, setOpen] = useState(false)
  const payload = event.payload as {
    call_id: string
    tool: string
    args?: Record<string, unknown>
    reason?: string
    effect?: string
    ok?: boolean
    summary?: string
    data?: unknown
    error?: string | null
    duration_ms?: number
  }
  return (
    <div className={`wb-tool ${payload.ok === false ? 'failed' : ''}`} data-testid="wb-tool">
      <button className="wb-tool-head" onClick={() => setOpen((value) => !value)}>
        <span className="wb-tool-name">{payload.tool}</span>
        {payload.ok !== undefined
          ? <span className={`wb-dot ${payload.ok ? 'ok' : 'bad'}`} />
          : <span className="wb-dot pending" />}
        <span className="wb-tool-meta">{payload.summary ?? payload.reason ?? payload.effect ?? ''}</span>
        <span className="wb-caret">{open ? '▾' : '▸'}</span>
      </button>
      {open && (
        <div className="wb-tool-body">
          {payload.args && <div className="wb-kv"><b>args</b><code>{fmtArgs(payload.args)}</code></div>}
          {payload.summary && <div className="wb-kv"><b>summary</b><span>{payload.summary}</span></div>}
          {payload.error && <div className="wb-kv bad"><b>error</b><span>{payload.error}</span></div>}
          {payload.duration_ms !== undefined && <div className="wb-kv"><b>duration</b><span>{payload.duration_ms} ms</span></div>}
          {payload.data !== undefined && (
            <pre className="wb-json">{JSON.stringify(payload.data, null, 2).slice(0, 4000)}</pre>
          )}
          <button className="wb-link" onClick={onOpen}>查看执行凭据</button>
        </div>
      )}
    </div>
  )
}

export function AgentWorkbench({ docked = false, onApprovalCount }: { docked?: boolean; onApprovalCount?: (count: number) => void }) {
  const drawerOpen = useAgent((s) => s.open)
  const open = docked || drawerOpen
  const toggle = useAgent((s) => s.toggle)
  const connected = useAgent((s) => s.connected)
  const model = useAgent((s) => s.model)
  const projectId = useAgent((s) => s.projectId)
  const connect = useAgent((s) => s.connect)
  const zh = useLocale((s) => s.locale) === 'zh'
  const l = (cn: string, en: string) => (zh ? cn : en)

  const [thread, setThread] = useState<A3Thread | null>(null)
  const [threads, setThreads] = useState<A3Thread[]>([])
  const [events, setEvents] = useState<A3Event[]>([])
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [tab, setTab] = useState<'chat' | 'knowledge' | 'skills' | 'assets' | 'memory' | 'provider'>('chat')
  const [resource, setResource] = useState<{ knowledge: unknown[]; skills: unknown[]; assets: unknown[]; memory: unknown[] }>({
    knowledge: [], skills: [], assets: [], memory: [],
  })
  const [query, setQuery] = useState('')
  const [ingestPath, setIngestPath] = useState('')
  const [sources, setSources] = useState<any[]>([])
  const [provider, setProvider] = useState<{ configured: boolean; base_url: string; model: string; key_present: boolean } | null>(null)
  const [providerTest, setProviderTest] = useState('')
  const [embedder, setEmbedder] = useState<{ provider: string; dim: number } | null>(null)
  const [verification, setVerification] = useState<{ items: { name: string; status: string; detail: string }[]; ready: boolean } | null>(null)
  const [reportLink, setReportLink] = useState('')
  const [usage, setUsage] = useState<{ calls: number; prompt_tokens: number; completion_tokens: number; errors: number; cost: number; latency_p50_ms: number | null; latency_p95_ms: number | null } | null>(null)
  const [modelDraft, setModelDraft] = useState('')
  const [skillPath, setSkillPath] = useState('')
  const [showEvents, setShowEvents] = useState(false)
  const [stopping, setStopping] = useState(false)
  const decided = new Set(events.filter(event => event.type === 'approval_decided').map(event => event.payload.approval_id))
  const pendingCount = events.filter(event => event.type === 'approval_requested' && !decided.has(event.payload.approval_id)).length
  useEffect(() => { onApprovalCount?.(pendingCount) }, [onApprovalCount, pendingCount])
  const lastSeq = useRef(0)
  const bootRef = useRef<{ project: string | null }>({ project: null })

  const merge = useCallback((fresh: A3Event[]) => {
    setEvents((current) => {
      const seen = new Set(current.map((event) => event.seq))
      const merged = [...current, ...fresh.filter((event) => !seen.has(event.seq))]
      merged.sort((a, b) => a.seq - b.seq)
      lastSeq.current = merged.length ? merged[merged.length - 1].seq : 0
      return merged
    })
  }, [])

  useEffect(() => { if (open && !connected) void connect() }, [open, connected, connect])

  useEffect(() => {
    if (!open || !projectId) return
    // One bootstrap per project: connect() sets projectId after the first render, and
    // StrictMode re-runs effects; a shared promise keeps both from racing.
    if (bootRef.current.project === projectId) return
    bootRef.current.project = projectId
    const ensure = async () => {
      try {
        const stored = localStorage.getItem(THREAD_KEY)
        if (stored) {
          try {
            const loaded = await agent3.thread(stored)
            if (loaded.thread.project_id === projectId) {
              setThread(loaded.thread)
              setEvents(loaded.events)
              lastSeq.current = loaded.events.length ? loaded.events[loaded.events.length - 1].seq : 0
              setThreads(await agent3.threads(projectId).catch(() => []))
              return
            }
          } catch { /* stale thread from another project */ }
        }
        // Reuse the project's latest thread instead of piling up empty ones.
        const existing = await agent3.threads(projectId).catch(() => [])
        if (existing.length) {
          localStorage.setItem(THREAD_KEY, existing[0].id)
          const loaded = await agent3.thread(existing[0].id)
          setThread(loaded.thread)
          setEvents(loaded.events)
          lastSeq.current = loaded.events.length ? loaded.events[loaded.events.length - 1].seq : 0
          setThreads(existing)
          return
        }
        const created = await agent3.createThread(projectId, '工程会话')
        localStorage.setItem(THREAD_KEY, created.id)
        setThread(created)
        setThreads(await agent3.threads(projectId).catch(() => []))
      } catch (caught) {
        bootRef.current.project = null
        setError(caught instanceof Error ? caught.message : String(caught))
      }
    }
    void ensure()
  }, [open, projectId])

  useEffect(() => {
    if (!open || !thread) return
    let source: EventSource | undefined
    let retry: number | undefined
    const types = ['user_message', 'assistant_message', 'reasoning', 'plan', 'tool_call',
      'tool_result', 'approval_requested', 'approval_decided', 'error', 'run_state', 'checkpoint']
    const handler = (raw: MessageEvent) => {
      try {
        const event = JSON.parse(raw.data) as A3Event
        merge([event])
        // One finished turn is the moment the cost changes; refresh the badge.
        if (event.type === 'assistant_message' && projectId) {
          void agent3.usage(projectId).then(setUsage).catch(() => undefined)
        }
      } catch { /* ignore malformed */ }
    }
    const subscribe = () => {
      const stream = new EventSource(agent3.streamUrl(thread.id, lastSeq.current))
      source = stream
      types.forEach((type) => stream.addEventListener(type, handler as EventListener))
      stream.onerror = () => { stream.close(); retry = window.setTimeout(subscribe, 1500) }
    }
    subscribe()
    return () => { source?.close(); window.clearTimeout(retry) }
  }, [open, thread, merge, projectId])

  const loadThreads = async () => {
    if (!projectId) return
    try { setThreads(await agent3.threads(projectId)) } catch { setThreads([]) }
  }

  const switchThread = async (next: A3Thread) => {
    setThread(next)
    localStorage.setItem(THREAD_KEY, next.id)
    try {
      const loaded = await agent3.thread(next.id)
      setEvents(loaded.events)
      lastSeq.current = loaded.events.length ? loaded.events[loaded.events.length - 1].seq : 0
    } catch { setEvents([]); lastSeq.current = 0 }
    void loadThreads()
  }

  const newThread = async () => {
    if (!projectId) return
    const created = await agent3.createThread(projectId, l('工程会话', 'Engineering thread'))
    await switchThread(created)
  }

  const renameThread = async () => {
    if (!thread) return
    const next = window.prompt(l('会话名称', 'Thread name'), thread.title)
    if (!next || !next.trim() || next.trim() === thread.title) return
    const updated = await agent3.rename(thread.id, next.trim())
    setThread(updated)
    await loadThreads()
  }

  const deleteThread = async () => {
    if (!thread) return
    if (!window.confirm(l(`删除「${thread.title}」？事件记录也会删除。`, `Delete "${thread.title}" and its events?`))) return
    try {
      await agent3.remove(thread.id)
      localStorage.removeItem(THREAD_KEY)
      const remaining = await agent3.threads(projectId ?? '').catch(() => [])
      setThreads(remaining)
      if (remaining.length) {
        await switchThread(remaining[0])
      } else if (projectId) {
        const created = await agent3.createThread(projectId, l('工程会话', 'Engineering thread'))
        await switchThread(created)
      }
    } catch (caught) { setError(String(caught)) }
  }

  const resumeRun = async () => {
    if (!thread) return
    try {
      await agent3.resume(thread.id)
      setThread({ ...thread, status: 'running' })
    } catch (caught) { setError(String(caught)) }
  }

  const stopRun = async () => {
    if (!thread) return
    try {
      const result = await agent3.stop(thread.id)
      setStopping(result.status === 'stopping')
      // The worker aborts the model call; the stream reports the cancelled run.
      window.setTimeout(() => setStopping(false), 8000)
    } catch (caught) { setError(String(caught)) }
  }

  const refreshResources = async () => {
    if (!projectId) return
    const [skills, assets, memory, info] = await Promise.all([
      agent3.skills(projectId).catch(() => []),
      agent3.assets(projectId).catch(() => []),
      agent3.memory(projectId).catch(() => []),
      agent3.provider().catch(() => null),
    ])
    setResource((current) => ({ ...current, skills, assets, memory }))
    setEmbedder(await agent3.embedder().catch(() => null))
    setVerification(await agent3.verifier(projectId).catch(() => null))
    setUsage(await agent3.usage(projectId).catch(() => null))
    setProvider(info)
    setModelDraft((current) => current || info?.model || '')
  }

  useEffect(() => { if (open && tab !== 'chat') void refreshResources() }, [open, tab])
  useEffect(() => { if (open) void loadThreads() }, [open, projectId, thread?.id])
  useEffect(() => { if (open && projectId) void refreshResources() }, [open, projectId])

  const send = async () => {
    const text = draft.trim()
    if (!text) return
    let active = thread
    if (!active && projectId) {
      active = await agent3.createThread(projectId, 'Engineering thread')
      localStorage.setItem(THREAD_KEY, active.id)
      setThread(active)
    }
    if (!active) return
    setDraft('')
    setBusy(true)
    setError('')
    try {
      // 202: the run is queued; events arrive on the SSE stream.
      await agent3.turn(active.id, text)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught))
    } finally {
      setBusy(false)
    }
  }

  const decide = async (approvalId: string, approved: boolean,
                        scope: 'once' | 'thread' | 'project' = 'once') => {
    setBusy(true)
    try {
      await agent3.decide(approvalId, approved, scope)
      // The resumed run streams its remaining events on the same thread.
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught))
    } finally {
      setBusy(false)
    }
  }

  if (!open) return null

  return (
    <section className={`wb${docked ? " wb-docked" : ""}`} data-testid="agent-drawer" aria-label={l('工程 Agent', 'Engineering agent')}>
      <header className="wb-head">
        {!docked && <span className="wb-title">{l('工程 Agent', 'Engineering agent')}</span>}
        <span className={`wb-badge ${connected ? 'ok' : 'off'}`}>{connected ? l('已连接', 'connected') : l('未连接', 'offline')}</span>
        {model?.configured && <span className="wb-badge">{model.model}</span>}
        <select
          className="wb-thread-select"
          data-testid="wb-thread-select"
          value={thread?.id ?? ''}
          onChange={(event) => {
            const next = threads.find((item) => item.id === event.target.value)
            if (next) void switchThread(next)
          }}
        >
          {!thread && <option value="">{l('正在打开会话…', 'opening…')}</option>}
          {threads.length === 0 && thread && <option value={thread.id}>{thread.title}</option>}
          {threads.map((item) => (
            <option key={item.id} value={item.id}>{item.title} · {item.status}</option>
          ))}
        </select>
        <span className="wb-badge">{thread?.status ?? 'idle'}</span>
        <span className="wb-spacer" />
        <details className="wb-options"><summary aria-label={l('会话操作', 'Session actions')}>⋯</summary><div className="wb-options-body">
        {usage && usage.calls > 0 && (
          <span className="wb-badge" data-testid="wb-usage" title={`p50 ${usage.latency_p50_ms ?? '—'} ms · p95 ${usage.latency_p95_ms ?? '—'} ms`}>
            {usage.calls} {l('次调用', 'calls')} · {(usage.prompt_tokens + usage.completion_tokens).toLocaleString()} tok
            {usage.errors > 0 ? ` · ${usage.errors} ${l('失败', 'failed')}` : ''}
          </span>
        )}
        {verification && (
          <span className={`wb-badge ${verification.ready ? 'ok' : 'off'}`} data-testid="wb-verifier">
            {verification.ready ? l('已验证', 'verified')
              : `${l('未验证', 'unverified')} ${verification.items.filter((item) => item.status !== 'pass').length}`}
          </span>
        )}
        <button className="wb-ghost" data-testid="wb-report" onClick={async () => {
          if (!projectId) return
          try {
            const result = await agent3.report(projectId)
            setReportLink(`/api/artifacts/${result.html_artifact_id}/raw`)
          } catch (caught) { setError(String(caught)) }
        }}>{l('生成报告', 'Report')}</button>
        {reportLink && (
          <a className="wb-link" data-testid="wb-report-link" href={reportLink}
             target="_blank" rel="noreferrer">{l('打开报告', 'Open')}</a>
        )}
        <button className="wb-ghost" data-testid="wb-rename-thread" onClick={() => void renameThread()}>{l('改名', 'Rename')}</button>
        <button className="wb-ghost" data-testid="wb-delete-thread" onClick={() => void deleteThread()}>{l('删除', 'Delete')}</button>
        <button className="wb-ghost" onClick={() => void refreshResources()}>{l('刷新', 'Refresh')}</button>
        </div></details>
        <button className="wb-ghost" data-testid="wb-new-thread" onClick={() => void newThread()}>{l('新会话', 'New')}</button>
        {thread?.status === 'paused' && (
          <button className="wb-ghost" data-testid="wb-resume" onClick={() => void resumeRun()}>{l('继续', 'Resume')}</button>
        )}
        {(thread?.status === 'running' || stopping) && (
          <button className="wb-ghost" data-testid="wb-stop" disabled={stopping} onClick={() => void stopRun()}>
            {stopping ? l('正在停止…', 'stopping…') : l('停止', 'Stop')}
          </button>
        )}
        {!docked && <button className="wb-ghost" onClick={toggle} aria-label={l('收起', 'Collapse')}>✕</button>}
      </header>

      <div className="wb-tabs">
        {(['chat', 'knowledge', 'skills', 'assets', 'memory', 'provider'] as const).map((item) => (
          <button key={item} className={`wb-tab ${tab === item ? 'active' : ''}`} onClick={() => setTab(item)}>
            {item === 'chat' ? l('会话', 'Chat') : item === 'knowledge' ? l('知识库', 'Knowledge')
              : item === 'skills' ? 'Skills' : item === 'assets' ? l('几何资产', 'Models')
                : item === 'memory' ? l('记忆', 'Memory') : l('Provider', 'Provider')}
          </button>
        ))}
        <span className="wb-spacer" />
        <button className="wb-ghost" onClick={() => setShowEvents((value) => !value)}>
          {showEvents ? l('隐藏事件', 'Hide events') : l('事件', 'Events')}
        </button>
      </div>

      {tab === 'chat' ? (
        <>
          <div className="wb-stream" data-testid="wb-stream">
            {events.length === 0 && <p className="wb-empty">{l('说一句话开始：查看翼展 / 跑一次气动扫描 / 检索资料', 'Say something to start.')}</p>}
            {events.map((event) => {
              const eventSeq = event.seq
              const payload = event.payload as Record<string, any>
              if (event.type === 'user_message') {
                return <div key={event.seq} className="wb-msg user">{payload.text}</div>
              }
              if (event.type === 'assistant_message') {
                return <div key={event.seq} className="wb-msg assistant">{payload.content}</div>
              }
              if (event.type === 'reasoning') {
                return (
                  <details key={event.seq} className="wb-reasoning">
                    <summary>{l('思考', 'Thinking')}</summary>
                    <div>{payload.text}</div>
                  </details>
                )
              }
              if (event.type === 'plan') {
                return (
                  <div key={event.seq} className="wb-plan">
                    <b>{l('计划', 'Plan')}</b>
                    <ol>{(payload.steps ?? []).map((step: string) => <li key={step}>{step}</li>)}</ol>
                  </div>
                )
              }
              if (event.type === 'tool_call' || event.type === 'tool_result') {
                return <ToolCard key={event.seq} event={event} onOpen={() => setShowEvents(true)} />
              }
              if (event.type === 'approval_requested') {
                return (
                  <div key={event.seq} className="wb-approval" data-testid="wb-approval">
                    <div>
                      <b>{l('需要确认', 'Approval')}</b>
                      <span> {payload.tool} · {fmtArgs(payload.args ?? {})}</span>
                    </div>
                    {!decided.has(payload.approval_id) && <div className="wb-actions">
                      <select
                        className="wb-scope"
                        data-testid="wb-scope"
                        value={String((payload.scope as string) ?? 'once')}
                        onChange={(event) => {
                          const next = event.target.value
                          setEvents((current) => current.map((item) => (
                            item.seq === eventSeq
                              ? { ...item, payload: { ...item.payload, scope: next } }
                              : item
                          )))
                        }}
                      >
                        <option value="once">{l('仅这一次', 'Once')}</option>
                        <option value="thread">{l('本线程记住', 'Remember in thread')}</option>
                        <option value="project">{l('本项目记住', 'Remember in project')}</option>
                      </select>
                      <button className="wb-primary" disabled={busy}
                              onClick={() => void decide(payload.approval_id, true,
                                (payload.scope as 'once' | 'thread' | 'project') ?? 'once')}>
                        {l('允许', 'Allow')}
                      </button>
                      <button className="wb-ghost" disabled={busy} onClick={() => void decide(payload.approval_id, false)}>{l('拒绝', 'Deny')}</button>
                    </div>}
                  </div>
                )
              }
              if (event.type === 'approval_decided') {
                return <div key={event.seq} className="wb-note">{l('审批', 'Approval')}：{payload.approved ? l('已允许', 'allowed') : l('已拒绝', 'denied')}</div>
              }
              if (event.type === 'error') {
                return <div key={event.seq} className="wb-error">{payload.message}</div>
              }
              if (showEvents) {
                return <div key={event.seq} className="wb-note">{event.type}: {JSON.stringify(payload).slice(0, 200)}</div>
              }
              return null
            })}
          </div>
          {error && <div className="wb-error">{error}</div>}
          <footer className="wb-composer">
            <textarea
              data-testid="agent-input"
              value={draft}
              placeholder={l('继续告诉 Agent 做什么…', 'Tell the agent what to do next…')}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey) {
                  event.preventDefault()
                  void send()
                }
              }}
            />
            <button className="wb-primary" data-testid="agent-send" disabled={busy || !draft.trim()} onClick={() => void send()}>
              {busy ? l('运行中…', 'running…') : l('发送', 'Send')}
            </button>
          </footer>
        </>
      ) : (
        <div className="wb-resource">
          {tab === 'knowledge' && (
            <>
              <div className="wb-row">
                <input value={ingestPath} onChange={(event) => setIngestPath(event.target.value)}
                       placeholder={l('要导入的本地文件绝对路径', 'Absolute path to ingest')} />
                <button className="wb-primary" disabled={!ingestPath.trim()} onClick={async () => {
                  if (!projectId) return
                  try {
                    const result = await agent3.ingest(projectId, ingestPath.trim())
                    setQuery('')
                    setResource((current) => ({ ...current, knowledge: [result] }))
                    setSources(await agent3.sources(projectId))
                  } catch (caught) { setError(String(caught)) }
                }}>{l('导入', 'Ingest')}</button>
              </div>
              <p className="wb-note" data-testid="wb-embedder">
                {l('嵌入模型', 'Embedder')}：{embedder ? `${embedder.provider} · ${embedder.dim}d` : '—'}
                <button className="wb-ghost" style={{ marginLeft: 8 }} onClick={async () => {
                  if (!projectId) return
                  try {
                    const result = await agent3.reindex(projectId)
                    setError('')
                    setSources((current) => current)
                    setQuery((value) => value)
                    await refreshResources()
                    setProviderTest(`${l('已重建', 'reindexed')} ${result.chunks} ${l('块', 'chunks')}`)
                  } catch (caught) { setError(String(caught)) }
                }}>{l('重建索引', 'Reindex')}</button>
              </p>
              <div className="wb-row">
                <input value={query} onChange={(event) => setQuery(event.target.value)}
                       placeholder={l('检索：Sref / 参考面积', 'Search the knowledge base')} />
                <button className="wb-ghost" disabled={!query.trim()} onClick={async () => {
                  if (!projectId) return
                  try {
                    const result = await agent3.search(projectId, query.trim())
                    setResource((current) => ({ ...current, knowledge: result.results }))
                  } catch (caught) { setError(String(caught)) }
                }}>{l('检索', 'Search')}</button>
              </div>
              <ul className="wb-list">
                {(resource.knowledge as any[]).map((item) => (
                  <li key={item.id ?? item.source_id}>
                    <b>{item.source_path ?? item.path}</b>
                    {item.page ? <span> p.{item.page}</span> : <span className="wb-note"> · {l('无页码', 'no page')}</span>}
                    {item.generation ? <span className="wb-note"> · g{item.generation}</span> : null}
                    <p>{item.text?.slice(0, 220) ?? `${item.chunks} chunks`}</p>
                  </li>
                ))}
              </ul>
              {sources.length > 0 && (
                <ul className="wb-list">
                  {sources.map((item) => (
                    <li key={item.id}>
                      <b>{item.path}</b> <span className="wb-note">g{item.generation} · {item.status}</span>
                      {item.status === 'active' && (
                        <button className="wb-ghost" onClick={async () => {
                          await agent3.removeSource(item.id)
                          setSources(await agent3.sources(projectId!))
                        }}>{l('移除', 'Remove')}</button>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
          {tab === 'skills' && (
            <>
              <div className="wb-row">
                <input value={skillPath} onChange={(event) => setSkillPath(event.target.value)}
                       placeholder={l('Skill 目录绝对路径（含 SKILL.md）', 'Skill directory with SKILL.md')} />
                <button className="wb-primary" disabled={!skillPath.trim()} onClick={async () => {
                  if (!projectId) return
                  try {
                    await agent3.installSkill(projectId, skillPath.trim())
                    await refreshResources()
                  } catch (caught) { setError(String(caught)) }
                }}>{l('安装并启用', 'Install')}</button>
              </div>
              <ul className="wb-list">
                {(resource.skills as any[]).map((item) => (
                  <li key={item.id}>
                    <b>{item.name}</b>
                    <span className="wb-note"> {item.version} · {item.state} · {item.digest}</span>
                    <p>{(item.permissions ?? []).join(', ') || l('未声明工具', 'no tools declared')}</p>
                    {item.scripts?.length ? (
                      <p className="wb-note">{l('脚本', 'scripts')}: {(item.scripts as string[]).join(', ')}</p>
                    ) : null}
                    <div className="wb-actions">
                      <button className="wb-ghost" onClick={async () => {
                        const result = await agent3.trialSkill(projectId!, item.name)
                        setError(result.passed ? '' : l('夹具未通过', 'fixtures failed'))
                        await refreshResources()
                      }}>{l('试跑', 'Trial')}</button>
                      <button className="wb-primary" onClick={async () => {
                        try {
                          await agent3.enableSkill(projectId!, item.name)
                        } catch (caught) { setError(String(caught)) }
                        await refreshResources()
                      }}>{l('启用', 'Enable')}</button>
                      <button className="wb-ghost" onClick={async () => {
                        await agent3.revokeSkill(projectId!, item.name)
                        await refreshResources()
                      }}>{l('撤销', 'Revoke')}</button>
                    </div>
                  </li>
                ))}
                {!resource.skills.length && <li className="wb-empty">{l('还没有 Skill', 'No skills yet')}</li>}
              </ul>
            </>
          )}
          {tab === 'assets' && (
            <>
            <div className="wb-row">
              <button className="wb-primary" onClick={async () => {
                if (!projectId) return
                try {
                  await agent3.assetFromProject(projectId)
                  await refreshResources()
                } catch (caught) { setError(String(caught)) }
              }}>{l('登记当前项目几何', 'Register current geometry')}</button>
            </div>
            <ul className="wb-list">
              {(resource.assets as any[]).map((item) => (
                <li key={item.id}><b>{item.name}</b> <span>r{item.revision} · {item.units}</span></li>
              ))}
              {!resource.assets.length && <li className="wb-empty">{l('还没有几何资产；先构建一次几何再登记', 'No geometry assets yet')}</li>}
            </ul>
            </>
          )}
          {tab === 'memory' && (
            <ul className="wb-list">
              {(resource.memory as any[]).map((item) => (
                <li key={item.id}>
                  <b>{item.kind}</b> <span>{item.status}</span>
                  <p>{item.text}</p>
                  {item.status === 'proposed' && (
                    <div className="wb-actions">
                      <button className="wb-primary" onClick={async () => { await agent3.decideMemory(item.id, true); await refreshResources() }}>{l('记住', 'Keep')}</button>
                      <button className="wb-ghost" onClick={async () => { await agent3.decideMemory(item.id, false); await refreshResources() }}>{l('忽略', 'Drop')}</button>
                    </div>
                  )}
                  {item.status === 'approved' && (
                    <div className="wb-actions">
                      <button className="wb-ghost" onClick={async () => { await agent3.forgetMemory(item.id); await refreshResources() }}>{l('忘记', 'Forget')}</button>
                    </div>
                  )}
                </li>
              ))}
              {!resource.memory.length && <li className="wb-empty">{l('还没有记忆', 'No memory yet')}</li>}
            </ul>
          )}
          {tab === 'provider' && (
            <>
              <ul className="wb-list">
                <li><b>{provider?.model ?? '—'}</b> <span className="wb-note">{provider?.configured ? l('已配置', 'configured') : l('未配置', 'not configured')}</span></li>
                <li>{l('Base URL', 'Base URL')}：<code>{provider?.base_url ?? '—'}</code></li>
                <li>{l('API key', 'API key')}：{provider?.key_present ? l('已设置（不显示）', 'set (hidden)') : l('未设置', 'missing')}</li>
              </ul>
              <div className="wb-row">
                <input value={modelDraft} onChange={(event) => setModelDraft(event.target.value)}
                       placeholder={l('模型 ID', 'Model id')} />
                <button className="wb-ghost" onClick={async () => {
                  try {
                    await agent3.switchProvider(modelDraft.trim())
                    await refreshResources()
                  } catch (caught) { setError(String(caught)) }
                }}>{l('切换', 'Switch')}</button>
              </div>
              <div className="wb-row">
                <button className="wb-primary" onClick={async () => {
                  try {
                    const result = await agent3.testProvider()
                    setProviderTest(`${result.content || 'ok'} · ${result.latency_ms} ms`)
                  } catch (caught) { setProviderTest(String(caught)) }
                }}>{l('测试连接', 'Test')}</button>
                {providerTest && <span className="wb-note">{providerTest}</span>}
              </div>
              <p className="wb-note">{l('切换只在本次进程生效；重启后回到 .env 配置。', 'Switching applies to this process only; restart restores .env.')}</p>
            </>
          )}
          {error && <div className="wb-error">{error}</div>}
        </div>
      )}
    </section>
  )
}
