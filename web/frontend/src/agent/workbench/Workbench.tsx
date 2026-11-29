// Agent 3.0 workbench: one durable conversation, streamed events, real tools.
// Replaces the mode-based drawer; the event stream is the primary surface.
import { Fragment, useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useAgent } from '../store'
import { useLocale } from '../../i18n'
import { agent3, type A3Attachment, type A3Event, type A3Question, type A3QuestionAnswer, type A3Task, type A3Thread } from './api3'
import { TaskProgress } from './TaskProgress'
import { QuestionCarousel } from './QuestionCarousel'
import { InlineToolCall } from './InlineToolCall'
import { ProviderSettings } from './ProviderSettings'
import { MarkdownMessage } from './MarkdownMessage'
import { buildTranscript } from './transcript'
import './workbench.css'

const THREAD_KEY = 'webvsp.agent3.thread'
type TurnDelivery = { id: string; threadId: string; text: string; attachmentIds: string[]; failed: boolean }

/** The status shown under the composer, in the same words the thread uses. */
function statusText(status?: string): [string, string] {
  switch (status) {
    case 'running':
    case 'active': return ['运行中', 'Running']
    case 'waiting_approval': return ['等待确认', 'Waiting for approval']
    case 'waiting_question': return ['等待回答', 'Waiting for answer']
    case 'waiting_browser': return ['等待浏览器', 'Waiting for browser']
    case 'paused': return ['已暂停', 'Paused']
    case 'stopped': return ['已停止', 'Stopped']
    case 'completed': return ['已完成', 'Completed']
    case 'blocked': return ['已阻塞', 'Blocked']
    case 'failed': return ['失败', 'Failed']
    default: return ['就绪', 'Ready']
  }
}

function formatTokens(count: number): string {
  if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(1)}M tokens`
  if (count >= 1_000) return `${(count / 1_000).toFixed(1)}k tokens`
  return `${count} tokens`
}

const fmtArgs = (args: Record<string, unknown>) =>
  Object.entries(args)
    .filter(([key]) => !key.startsWith('__'))
    .map(([key, value]) => `${key}=${typeof value === 'string' ? value : JSON.stringify(value)}`)
    .join(' · ')

export function AgentWorkbench({ docked = false, onApprovalCount, onWorkspace }: { docked?: boolean; onApprovalCount?: (count: number) => void; onWorkspace?: () => void }) {
  const open = docked
  const connected = useAgent((s) => s.connected)
  const model = useAgent((s) => s.model)
  const projectId = useAgent((s) => s.projectId)
  const connect = useAgent((s) => s.connect)
  const zh = useLocale((s) => s.locale) === 'zh'
  const l = (cn: string, en: string) => (zh ? cn : en)

  const [thread, setThread] = useState<A3Thread | null>(null)
  const [threads, setThreads] = useState<A3Thread[]>([])
  const [events, setEvents] = useState<A3Event[]>([])
  const [task, setTask] = useState<A3Task | null>(null)
  const [answeredQuestions, setAnsweredQuestions] = useState<Record<string, A3QuestionAnswer>>({})
  const transcript = useMemo(() => buildTranscript(events), [events])
  const [draft, setDraft] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [view, setView] = useState<'chat' | 'resources' | 'activity'>('chat')
  const [resourceTab, setResourceTab] = useState<'knowledge' | 'skills' | 'assets' | 'memory' | 'provider'>('knowledge')
  const [resource, setResource] = useState<{ knowledge: unknown[]; skills: unknown[]; assets: unknown[]; memory: unknown[] }>({
    knowledge: [], skills: [], assets: [], memory: [],
  })
  const [query, setQuery] = useState('')
  const [sources, setSources] = useState<any[]>([])
  const [embedder, setEmbedder] = useState<{ provider: string; dim: number } | null>(null)
  const [verification, setVerification] = useState<{ items: { name: string; status: string; detail: string }[]; ready: boolean } | null>(null)
  const [reportLink, setReportLink] = useState('')
  const [usage, setUsage] = useState<{ calls: number; prompt_tokens: number; completion_tokens: number; errors: number; cost: number; latency_p50_ms: number | null; latency_p95_ms: number | null; last_prompt_tokens?: number | null; context_budget?: number } | null>(null)
  const [upload, setUpload] = useState<{ kind: 'knowledge' | 'skill' | 'asset'; file: File; phase: 'ready' | 'uploading' | 'processing' | 'done' | 'failed'; message?: string } | null>(null)
  const [attachments, setAttachments] = useState<A3Attachment[]>([])
  const [attachMenu, setAttachMenu] = useState(false)
  const [removeSource, setRemoveSource] = useState<any | null>(null)
  const [activityFilter, setActivityFilter] = useState<'all' | 'tools' | 'approvals' | 'errors'>('all')
  const [atBottom, setAtBottom] = useState(true)
  const streamRef = useRef<HTMLDivElement>(null)
  const fileRef = useRef<HTMLInputElement>(null)
  const attachRef = useRef<HTMLInputElement>(null)
  const attachScope = useRef<'session' | 'knowledge'>('session')
  const [stopping, setStopping] = useState(false)
  const [runActive, setRunActive] = useState(false)
  // Echo the sent text immediately; the thread event replaces it a moment later.
  const [pendingUser, setPendingUser] = useState<TurnDelivery | null>(null)
  const deliveries = useRef(new Map<string, TurnDelivery>())
  const activeThreadId = useRef<string | null>(null)
  const threadGeneration = useRef(0)
  const sending = useRef(false)
  const pendingVisible = pendingUser && !pendingUser.failed && pendingUser.threadId === thread?.id && !events.some(event =>
    event.type === 'user_message' && event.payload.client_message_id === pendingUser.id)
  const decided = new Set(events.filter(event => event.type === 'approval_decided').map(event => event.payload.approval_id))
  const pendingCount = events.filter(event => event.type === 'approval_requested' && !decided.has(event.payload.approval_id)).length
  useEffect(() => { onApprovalCount?.(pendingCount) }, [onApprovalCount, pendingCount])
  // Cursors are per thread: a new thread starts at sequence 1, so carrying the
  // previous thread's number would make the server skip every live event.
  const cursors = useRef(new Map<string, number>())
  const cursorFor = (threadId: string) => cursors.current.get(threadId) ?? 0
  const bootRef = useRef<{ project: string | null }>({ project: null })

  const merge = useCallback((threadId: string, fresh: A3Event[]) => {
    if (activeThreadId.current !== threadId) return
    setEvents((current) => {
      const bySeq = new Map(current.filter(event => event.thread_id === threadId).map(event => [event.seq, event]))
      for (const event of fresh) if (event.thread_id === threadId) bySeq.set(event.seq, event)
      return [...bySeq.values()].sort((a, b) => a.seq - b.seq)
    })
  }, [])

  const confirmDelivery = (event: A3Event) => {
    const pending = deliveries.current.get(event.thread_id)
    if (event.type !== 'user_message' || !pending || event.payload.client_message_id !== pending.id) return
    deliveries.current.delete(event.thread_id)
    setPendingUser(current => current?.id === pending.id ? null : current)
    if (pending.failed && activeThreadId.current === event.thread_id) {
      // A late SSE echo can arrive after we restored the draft on network error.
      // Clear that exact draft, but do not discard a newly edited message.
      setDraft(current => current === pending.text ? '' : current)
      setAttachments(current => current.filter(item => !pending.attachmentIds.includes(item.attachment_id)))
    }
  }

  const selectThread = (next: A3Thread, history: A3Event[] = []) => {
    threadGeneration.current++
    activeThreadId.current = next.id
    cursors.current.set(next.id, history.at(-1)?.seq ?? 0)
    setEvents(history)
    setThread(next)
    setRunActive(next.status === 'running' || next.status === 'active' || next.status === 'queued')
    const latestTask = [...history].reverse().find(event => event.type === 'task_progress')?.payload.task as A3Task | undefined
    setTask(latestTask && latestTask.thread_id === next.id ? latestTask : null)
    const answers: Record<string, A3QuestionAnswer> = {}
    history.filter(event => event.type === 'question_answered').forEach(event => {
      const payload = event.payload as { question_id?: string; answer?: A3QuestionAnswer }
      if (payload.question_id && payload.answer) answers[payload.question_id] = payload.answer
    })
    setAnsweredQuestions(answers)
    history.forEach(confirmDelivery)
    setPendingUser(deliveries.current.get(next.id) ?? null)
    setAtBottom(true)
  }

  useEffect(() => {
    if (!open || !thread) return
    const threadId = thread.id
    void agent3.engineeringTask(threadId).then(result => {
      if (activeThreadId.current !== threadId) return
      setTask(current => current && result.task && Date.parse(current.updated_at) > Date.parse(result.task.updated_at) ? current : result.task)
    }).catch(() => undefined)
  }, [open, thread?.id])

  useEffect(() => {
    if (!atBottom) return
    const element = streamRef.current
    if (element) element.scrollTop = element.scrollHeight
  }, [events.length, pendingVisible, atBottom, view])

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
              selectThread(loaded.thread, loaded.events)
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
          selectThread(loaded.thread, loaded.events)
          setThreads(existing)
          return
        }
        const created = await agent3.createThread(projectId, '工程会话')
        localStorage.setItem(THREAD_KEY, created.id)
        selectThread(created)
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
    const threadId = thread.id
    const generation = threadGeneration.current
    let closed = false
    const active = () => !closed && activeThreadId.current === threadId && threadGeneration.current === generation
    let source: EventSource | undefined
    let retry: number | undefined
    const types = ['user_message', 'assistant_message', 'reasoning', 'plan', 'tool_call',
      'tool_result', 'approval_requested', 'approval_decided', 'error', 'run_state', 'checkpoint',
      'checkpoint_saved', 'task_progress', 'question_requested', 'question_answered',
      'task_suspended', 'verification_warning']
    const handler = (raw: MessageEvent) => {
      try {
        const event = JSON.parse(raw.data) as A3Event
        if (!active() || event.thread_id !== threadId || !Number.isSafeInteger(event.seq) || event.seq <= cursorFor(threadId)) return
        cursors.current.set(threadId, event.seq)
        if (event.type === 'user_message') confirmDelivery(event)
        if (event.type === 'error') setRunActive(false)
        else if (event.type === 'task_progress') {
          const nextTask = (event.payload as { task?: A3Task }).task
          if (nextTask && nextTask.thread_id === threadId) setTask(nextTask)
        } else if (event.type === 'question_requested') {
          setRunActive(false)
          setThread(current => current?.id === threadId ? { ...current, status: 'waiting_question', last_seq: event.seq } : current)
        } else if (event.type === 'question_answered') {
          const payload = event.payload as { question_id?: string; answer?: A3QuestionAnswer }
          if (payload.question_id && payload.answer) setAnsweredQuestions(current => ({ ...current, [payload.question_id!]: payload.answer! }))
        } else if (event.type === 'task_suspended') {
          setTask(current => current ? { ...current, status: String((event.payload as any).status ?? 'paused') } : current)
        } else if (event.type === 'run_state') {
          const status = String(event.payload.status ?? '')
          const nextStatus = status === 'queued' || status === 'resumed' ? 'running' : status === 'cancelled' ? 'paused' : status
          if (['running', 'active', 'waiting_approval', 'waiting_question', 'waiting_browser', 'idle', 'failed', 'paused', 'stopped', 'completed', 'blocked'].includes(nextStatus)) {
            setRunActive(nextStatus === 'running' || nextStatus === 'active')
            setThread(current => current?.id === threadId ? { ...current, status: nextStatus, last_seq: event.seq } : current)
            setTask(current => {
              if (!current) return current
              // A new turn must not resurrect the previous turn's finished plan.
              if (nextStatus === 'running' && ['completed', 'stopped', 'blocked'].includes(current.status)) return null
              if (nextStatus === 'idle' && ['completed', 'stopped', 'blocked'].includes(current.status)) return { ...current, status: current.status }
              return { ...current, status: nextStatus }
            })
          }
          if (['idle', 'failed', 'cancelled'].includes(status) && projectId) {
            void agent3.usage(projectId).then(setUsage).catch(() => undefined)
          }
        }
        merge(threadId, [event])
        // One finished turn is the moment the cost changes; refresh the badge.
        if (event.type === 'assistant_message' && projectId) {
          void agent3.usage(projectId).then(setUsage).catch(() => undefined)
        }
      } catch { /* ignore malformed */ }
    }
    const subscribe = () => {
      if (!active()) return
      const stream = new EventSource(agent3.streamUrl(threadId, cursorFor(threadId)))
      source = stream
      types.forEach((type) => stream.addEventListener(type, handler as EventListener))
      stream.onerror = () => {
        // `error` is also an application SSE event. Only network errors reconnect.
        if (stream.readyState === EventSource.OPEN || !active()) return
        stream.close()
        window.clearTimeout(retry)
        retry = window.setTimeout(subscribe, 1500)
      }
    }
    subscribe()
    return () => { closed = true; source?.close(); window.clearTimeout(retry) }
  }, [open, thread?.id, merge, projectId])

  const loadThreads = async () => {
    if (!projectId) return
    try { setThreads(await agent3.threads(projectId)) } catch { setThreads([]) }
  }

  const switchThread = async (next: A3Thread) => {
    if (activeThreadId.current === next.id || sending.current) return
    selectThread(next)
    const generation = threadGeneration.current
    localStorage.setItem(THREAD_KEY, next.id)
    try {
      const loaded = await agent3.thread(next.id)
      // SSE may already contain events newer than this snapshot. Merge, never replace.
      if (generation === threadGeneration.current) {
        loaded.events.forEach(confirmDelivery)
        merge(next.id, loaded.events)
      }
    } catch { /* the stream still starts at zero and can replay history */ }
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

  const stopRunWithMode = async (mode: 'pause' | 'stop' = 'stop') => {
    if (!thread) return
    try {
      const result = await agent3.stop(thread.id, mode)
      setStopping(result.status === 'stopping')
      setRunActive(false)
      setThread(current => current ? { ...current, status: mode === 'pause' ? 'paused' : 'stopped' } : current)
      setTask(current => current ? { ...current, status: mode === 'pause' ? 'paused' : 'stopped' } : current)
      // The worker aborts the model call; the stream reports the cancelled run.
      window.setTimeout(() => setStopping(false), 8000)
    } catch (caught) { setError(String(caught)) }
  }

  const stopRun = () => stopRunWithMode('stop')

  const refreshResources = async () => {
    if (!projectId) return
    const [skills, assets, memory, sources] = await Promise.all([
      agent3.skills(projectId).catch(() => []),
      agent3.assets(projectId).catch(() => []),
      agent3.memory(projectId).catch(() => []),
      agent3.sources(projectId).catch(() => []),
    ])
    setSources(sources)
    setResource((current) => ({ ...current, skills, assets, memory }))
    setEmbedder(await agent3.embedder().catch(() => null))
    setVerification(await agent3.verifier(projectId).catch(() => null))
    setUsage(await agent3.usage(projectId).catch(() => null))
  }

  useEffect(() => { if (open && view === 'resources') void refreshResources() }, [open, view, resourceTab])
  useEffect(() => { if (open) void loadThreads() }, [open, projectId, thread?.id])
  useEffect(() => { if (open && projectId) void refreshResources() }, [open, projectId])

  const send = async () => {
    const text = draft.trim()
    if (!text || !thread || sending.current || runActive || busy) return
    const threadId = thread.id
    const prior = deliveries.current.get(threadId)
    const attachmentIds = attachments.map(item => item.attachment_id)
    const id = prior?.failed && prior.text === text && prior.attachmentIds.length === attachmentIds.length
      && prior.attachmentIds.every((item, index) => item === attachmentIds[index]) ? prior.id : crypto.randomUUID()
    const delivery = { id, threadId, text, attachmentIds, failed: false }
    deliveries.current.set(threadId, delivery)
    sending.current = true
    setDraft('')
    setAtBottom(true)
    setPendingUser(delivery)
    setBusy(true)
    setRunActive(true)
    setError('')
    const cursor = cursorFor(threadId)
    try {
      const { message: confirmed, status } = await agent3.turn(threadId, text, id, attachmentIds)
      // Do not advance the stream cursor from the POST receipt: earlier events may
      // still be in flight. The stream will replay and deduplicate this same event.
      if (confirmed) {
        confirmDelivery(confirmed)
        merge(threadId, [confirmed])
      }
      if (cursorFor(threadId) === cursor && !['queued', 'running'].includes(status)) setRunActive(false)
      setAttachments(current => current.filter(item => !attachmentIds.includes(item.attachment_id)))
    } catch (caught) {
      // If SSE already confirmed the send (even if its POST reply was lost), don't
      // put the same text back into the composer or reset the live run state.
      if (deliveries.current.get(threadId)?.id !== id) {
        setAttachments(current => current.filter(item => !attachmentIds.includes(item.attachment_id)))
        return
      }
      const failed = { ...delivery, failed: true }
      deliveries.current.set(threadId, failed)
      setRunActive(false)
      setPendingUser(failed)
      setDraft(current => current || text)
      setError(caught instanceof Error ? caught.message : String(caught))
    } finally {
      sending.current = false
      setBusy(false)
    }
  }

  // All questions of one paused turn must be answered before the Agent resumes,
  // so they are collected and submitted as one batch.
  const answerQuestions = async (batch: Array<{ question: A3Question; answer: A3QuestionAnswer }>) => {
    const pending = batch.filter(({ question }) => !answeredQuestions[question.question_id])
    if (!pending.length) return
    setBusy(true)
    try {
      for (const { question, answer } of pending) {
        await agent3.answerQuestion(question.question_id, answer)
        setAnsweredQuestions(current => ({ ...current, [question.question_id]: answer }))
      }
      setTask(current => current && current.status === 'waiting_question' ? { ...current, status: 'running' } : current)
      setRunActive(true)
    } finally { setBusy(false) }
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

  const pendingKind = useRef<'knowledge' | 'skill' | 'asset'>('knowledge')
  const pickFile = (kind: 'knowledge' | 'skill' | 'asset') => {
    pendingKind.current = kind
    if (fileRef.current) {
      fileRef.current.value = ''
      fileRef.current.click()
    }
  }
  const startUpload = async (file: File, kind: 'knowledge' | 'skill' | 'asset') => {
    setUpload({ kind, file, phase: 'uploading' })
    try {
      if (kind === 'knowledge' && projectId) await agent3.uploadKnowledge(projectId, file)
      if (kind === 'skill' && projectId) await agent3.uploadSkill(projectId, file)
      if (kind === 'asset' && projectId) await agent3.uploadAsset(projectId, file)
      setUpload({ kind, file, phase: 'done' })
      await refreshResources()
      if (kind === 'knowledge') setSources(await agent3.sources(projectId!).catch(() => []))
    } catch (caught) {
      setUpload({ kind, file, phase: 'failed', message: caught instanceof Error ? caught.message : String(caught) })
    }
  }
  const onFileChosen = (file?: File | null) => {
    if (!file) return
    setUpload({ kind: pendingKind.current, file, phase: 'ready' })
  }
  const onAttachChosen = async (files?: FileList | null) => {
    if (!files?.length) return
    // A fresh conversation has no thread yet; attachments belong to one, so create it
    // here instead of refusing the file the user just picked.
    let active = thread
    if (!active && projectId) {
      active = await agent3.createThread(projectId, l('工程会话', 'Engineering thread'))
      await switchThread(active)
    }
    if (!active) { setError(l('请先打开一个会话', 'Open a session first')); return }
    if (attachScope.current === 'knowledge' && projectId) {
      for (const file of Array.from(files)) await startUpload(file, 'knowledge')
      return
    }
    try {
      const results = await Promise.all(Array.from(files).map(file => agent3.attach(active.id, file)))
      setAttachments(current => [...current, ...results])
      setAttachMenu(false)
    } catch (caught) { setError(caught instanceof Error ? caught.message : String(caught)) }
  }
  const filteredActivity = events.filter((event) => activityFilter === 'all'
    ? true
    : activityFilter === 'tools' ? ['tool_call', 'tool_result', 'plan'].includes(event.type)
      : activityFilter === 'approvals' ? ['approval_requested', 'approval_decided'].includes(event.type)
        : event.type === 'error')

  /** Every question raised by one paused turn, de-duplicated and in emit order. */
  const questionGroup = (event: A3Event): A3Question[] => {
    const same = events.filter(item => item.type === 'question_requested'
      && (event.run_id ? item.run_id === event.run_id : item.seq === event.seq))
    const seen = new Set<string>()
    const group: A3Question[] = []
    for (const item of same.length ? same : [event]) {
      const payload = item.payload as unknown as A3Question
      if (!payload?.question_id || !Array.isArray(payload.options) || seen.has(payload.question_id)) continue
      seen.add(payload.question_id)
      group.push(payload)
    }
    return group
  }

  function renderReplyEvent(event: A3Event) {
    const eventSeq = event.seq
    const payload = event.payload as Record<string, any>
    if (event.type === 'assistant_message') return <MarkdownMessage content={String(payload.content ?? '')} />
    if (event.type === 'task_progress') {
      const nextTask = payload.task as A3Task | undefined
      return nextTask ? <TaskProgress task={nextTask} l={l} onPause={() => void stopRunWithMode('pause')} onResume={() => void resumeRun()} onStop={() => void stopRunWithMode('stop')} /> : null
    }
    if (event.type === 'question_requested') {
      const question = payload as unknown as A3Question
      if (!question.question_id || !Array.isArray(question.options)) return null
      const group = questionGroup(event)
      // One carousel per paused turn, anchored at its first question.
      if (group.length > 1 && group[0].question_id !== question.question_id) return null
      if (event.run_id && events.some(item => item.run_id === event.run_id && item.type === 'run_state' && item.payload.status === 'cancelled')) {
        return <div className="wb-note">{question.question} · {l('任务已停止，问题已过期', 'Run stopped; question expired')}</div>
      }
      // Answered? Replace the whole card with one readable line per choice.
      const answeredAll = group.every(item => answeredQuestions[item.question_id])
      if (answeredAll) {
        return <div className="wb-answer-note" data-testid="wb-answer-note">
          {group.map(item => {
            const answer = answeredQuestions[item.question_id]
            const picked = (answer.selected ?? []).map(id => item.options.find(option => option.id === id)?.label ?? id)
            if (answer.custom) picked.push(answer.custom)
            return <p key={item.question_id}>
              <span>{item.question}</span>{l('已选择：', 'Selected: ')}{picked.filter(Boolean).join(l('、', ', ')) || l('（跳过）', '(skipped)')}
            </p>
          })}
        </div>
      }
      return <QuestionCarousel questions={group} answered={answeredQuestions} l={l} busy={busy}
        onSubmit={answerQuestions} />
    }
    if (event.type === 'reasoning') return <details className="wb-reasoning">
      <summary className="wb-inline-summary"><span className="wb-disclosure" aria-hidden="true" />{l('思考过程', 'Reasoning')}</summary>
      <div className="wb-tool-body wb-reasoning-text">{payload.text}</div>
    </details>
    if (event.type === 'plan') return <details className="wb-plan">
      <summary className="wb-inline-summary"><span className="wb-disclosure" aria-hidden="true" />{l('计划', 'Plan')}</summary>
      <div className="wb-tool-body"><ol>{(payload.steps ?? []).map((step: string, index: number) => <li key={index}>{step}</li>)}</ol></div>
    </details>
    if (event.type === 'approval_requested') {
      if (decided.has(payload.approval_id)) return <details className="wb-reasoning">
        <summary className="wb-inline-summary"><span className="wb-disclosure" aria-hidden="true" />{l('审批', 'Approval')} · {payload.tool}</summary>
        <div className="wb-tool-body">{fmtArgs(payload.args ?? {})}</div>
      </details>
      return <div className="wb-approval" data-testid="wb-approval">
        <div><b>{l('需要确认', 'Approval')}</b><span> {payload.tool}</span><p className="wb-note">{fmtArgs(payload.args ?? {})}</p></div>
        <div className="wb-actions">
          <select className="wb-scope" data-testid="wb-scope" value={String(payload.scope ?? 'once')}
            onChange={(event) => {
              const next = event.target.value
              setEvents((current) => current.map((item) => item.seq === eventSeq ? { ...item, payload: { ...item.payload, scope: next } } : item))
            }}>
            <option value="once">{l('仅这一次', 'Once')}</option>
            <option value="thread">{l('本线程记住', 'This thread')}</option>
            <option value="project">{l('本项目记住', 'This project')}</option>
          </select>
          <button className="wb-primary" disabled={busy} onClick={() => void decide(payload.approval_id, true, (payload.scope as 'once' | 'thread' | 'project') ?? 'once')}>{l('允许', 'Allow')}</button>
          <button className="wb-ghost" disabled={busy} onClick={() => void decide(payload.approval_id, false)}>{l('拒绝', 'Deny')}</button>
        </div>
      </div>
    }
    if (event.type === 'approval_decided') return <div key={event.seq} className="wb-note">{l('审批', 'Approval')}：{payload.expired ? l('已过期', 'expired') : payload.approved ? l('已允许', 'allowed') : l('已拒绝', 'denied')}</div>
    if (event.type === 'verification_warning') {
      const warnings = Array.isArray(payload.warnings) ? payload.warnings.map(String).filter(Boolean) : []
      return warnings.length ? <div key={event.seq} className="wb-note wb-warning">{l('验证提示：', 'Verification warning: ')}{warnings.join(l('；', '; '))}</div> : null
    }
    if (event.type === 'error') return <div key={event.seq} className="wb-error">{payload.message}</div>
    if (event.type === 'run_state' && payload.status === 'cancelled') return <div key={event.seq} className="wb-note">{l('本轮已停止，已完成的记录保留。', 'Stopped; finished records are kept.')}</div>
    return null
  }

  const running = runActive || busy || thread?.status === 'running' || thread?.status === 'active'
    || thread?.status === 'queued'
  // The dock follows the live turn: a finished task leaves a clean composer instead of a
  // stale "in progress" panel, and an idle thread never claims the run is still going.
  const dockableTask = task && (
    task.status === 'running' || task.status === 'active' || task.status === 'queued' ||
    task.status === 'waiting_approval' || task.status === 'waiting_question' || task.status === 'waiting_browser' ||
    (task.status === 'paused' && thread?.status !== 'idle') ||
    (task.status === 'stopped' && thread?.status !== 'idle')
  ) ? task : null
  const statusKey = running ? 'running' : (thread?.status ?? 'idle')
  const turns = events.filter((event) => event.type === 'assistant_message').length
  const steps = events.filter((event) => event.type === 'tool_call').length
  const totalTokens = usage ? usage.prompt_tokens + usage.completion_tokens : 0
  const contextPercent = usage?.last_prompt_tokens && usage.context_budget
    ? Math.min(100, Math.round((usage.last_prompt_tokens / usage.context_budget) * 100)) : null

  if (!open) return null
  return (
    <section className={`wb${docked ? ' wb-docked' : ''}`} data-testid="agent-drawer" aria-label={l('工程 Agent', 'Engineering agent')}>
      <input ref={fileRef} type="file" hidden aria-hidden="true" onChange={(event) => void onFileChosen(event.target.files?.[0])} />
      <input ref={attachRef} type="file" hidden multiple accept="image/*,.pdf,.txt,.md,.csv" aria-hidden="true" onChange={(event) => void onAttachChosen(event.target.files)} />
      <header className="wb-head">
        {!docked && <span className="wb-title">{l('工程 Agent', 'Engineering agent')}</span>}
        <div className="wb-session-status">
          <span className={`wb-badge ${connected ? 'ok' : 'off'}`}>{connected ? l('已连接', 'Connected') : l('未连接', 'Offline')}</span>
          {model?.configured && <span className="wb-model" title={model.model}>{model.model}</span>}
        </div>
        <div className="wb-session-controls">
          <select className="wb-thread-select" data-testid="wb-thread-select" value={thread?.id ?? ''}
            aria-label={l('选择会话', 'Select thread')}
            onChange={(event) => {
              const next = threads.find((item) => item.id === event.target.value)
              if (next) void switchThread(next)
            }}>
            {!thread && <option value="">{l('正在打开会话…', 'opening…')}</option>}
            {threads.length === 0 && thread && <option value={thread.id}>{thread.title}</option>}
            {threads.map((item) => <option key={item.id} value={item.id}>{item.title} · {item.status}</option>)}
          </select>
          <button className="wb-ghost" data-testid="wb-new-thread" onClick={() => void newThread()}>{l('新会话', 'New')}</button>
          {(thread?.status === 'paused' || thread?.status === 'failed' || thread?.status === 'waiting_browser') && <button className="wb-ghost" data-testid="wb-resume" onClick={() => void resumeRun()}>{l('继续', 'Resume')}</button>}
          <details className="wb-options"><summary aria-label={l('会话操作', 'Session actions')}>⋯</summary><div className="wb-options-body">
            {usage && usage.calls > 0 && <span className="wb-badge" data-testid="wb-usage">{usage.calls} {l('次调用', 'calls')} · {(usage.prompt_tokens + usage.completion_tokens).toLocaleString()} tok</span>}
            {verification && <span className={`wb-badge ${verification.ready ? 'ok' : 'off'}`} data-testid="wb-verifier">{verification.ready ? l('已验证', 'verified') : `${l('未验证', 'unverified')} ${verification.items.filter((item) => item.status !== 'pass').length}`}</span>}
            <button className="wb-ghost" data-testid="wb-report" onClick={async () => {
              if (!projectId) return
              try { const result = await agent3.report(projectId); setReportLink(`/api/artifacts/${result.html_artifact_id}/raw`) }
              catch (caught) { setError(String(caught)) }
            }}>{l('生成报告', 'Report')}</button>
            {reportLink && <a className="wb-link" data-testid="wb-report-link" href={reportLink} target="_blank" rel="noreferrer">{l('打开报告', 'Open report')}</a>}
            <button className="wb-ghost" data-testid="wb-rename-thread" onClick={() => void renameThread()}>{l('改名', 'Rename')}</button>
            <button className="wb-ghost" data-testid="wb-delete-thread" onClick={() => void deleteThread()}>{l('删除会话', 'Delete')}</button>
            <button className="wb-ghost" onClick={() => void refreshResources()}>{l('刷新资源', 'Refresh')}</button>
          </div></details>
        </div>
      </header>

      <div className="wb-nav" role="tablist" aria-label={l('工作台导航', 'Workbench views')}>
        {([['chat', l('对话', 'Chat')], ['resources', l('资源', 'Resources')], ['activity', l('活动', 'Activity')]] as const).map(([id, label]) => (
          <button key={id} role="tab" aria-selected={view === id} className={view === id ? 'is-active' : ''}
            data-testid={`wb-nav-${id}`} onClick={() => setView(id)}>{label}</button>
        ))}
      </div>

      {view === 'chat' && <>
        <div className="wb-stream" data-testid="wb-stream" ref={streamRef}
          onScroll={(event) => {
            const element = event.currentTarget
            setAtBottom(element.scrollHeight - element.scrollTop - element.clientHeight < 40)
          }}>
          {events.length === 0 && !task && <p className="wb-empty">{l('说一句话开始：查看翼展 / 跑一次气动扫描 / 检索资料', 'Say something to start.')}</p>}
          {transcript.map(entry => {
            if (entry.kind === 'user') {
              const message = String(entry.event.payload.text ?? '')
              return <div key={entry.key} className="wb-msg user">{message}</div>
            }
            return <article key={entry.key} className="wb-reply" aria-label={l('Agent 回复', 'Agent reply')}>
              {entry.parts.map(part => part.kind === 'tool'
                ? <InlineToolCall key={part.call?.seq ?? part.result?.seq} record={part} ended={entry.ended || (thread?.status === 'idle' && thread.last_seq === cursorFor(thread.id))} l={l} projectId={projectId} onWorkspace={onWorkspace} onOpen={() => setView('activity')} />
                : <Fragment key={part.event.seq}>{renderReplyEvent(part.event)}</Fragment>)}
            </article>
          })}
          {pendingVisible && <div className="wb-msg user is-pending" aria-busy="true">{pendingUser.text}</div>}
          {!atBottom && <button className="wb-jump" onClick={() => { setAtBottom(true); const element = streamRef.current; if (element) element.scrollTop = element.scrollHeight }}>{l('跳到最新消息', 'Jump to latest')}</button>}
        </div>
        {error && <div className="wb-error">{error}</div>}
        {dockableTask && <div className="wb-todo-dock" data-testid="wb-todo-dock">
          <TaskProgress compact task={dockableTask} l={l} onPause={() => void stopRunWithMode('pause')} onResume={() => void resumeRun()} onStop={() => void stopRunWithMode('stop')} />
        </div>}
        <footer className="wb-composer">
          <div className="wb-composer-card">
            {attachments.length > 0 && <div className="wb-compose-attachment">
              {attachments.map((attachment) => <span key={attachment.attachment_id} className="wb-compose-chip" title={attachment.content_type}>
                {attachment.kind === 'image' ? '◉ ' : ''}{attachment.name}
                <button type="button" className="wb-chip-remove" aria-label={l(`移除附件 ${attachment.name}`, `Remove ${attachment.name}`)} onClick={() => setAttachments(current => current.filter(item => item.attachment_id !== attachment.attachment_id))}>×</button>
              </span>)}
            </div>}
            <textarea className="wb-compose-input" data-testid="agent-input" value={draft}
              aria-label={l('Agent 消息', 'Message to agent')}
              placeholder={l('继续告诉 Agent 做什么，Enter 发送，Shift+Enter 换行…', 'Tell the agent what to do next. Enter sends, Shift+Enter adds a line.')}
              onChange={(event) => setDraft(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && !event.shiftKey && !event.nativeEvent.isComposing) {
                  event.preventDefault()
                  if (!running) void send()
                }
              }} />
            <div className="wb-compose-actions">
              <div className="wb-attach">
                <button type="button" className="wb-attach-button" aria-label={l('添加附件', 'Add attachment')}
                  title={l('附件或加入知识库', 'Attach or add to knowledge')} aria-expanded={attachMenu}
                  onClick={() => setAttachMenu((value) => !value)}>
                  <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" aria-hidden="true"><path d="M10 4v12M4 10h12" /></svg>
                </button>
                {attachMenu && <div className="wb-attach-menu" role="menu">
                  <button type="button" role="menuitem" onClick={() => { attachScope.current = 'session'; setAttachMenu(false); attachRef.current?.click() }}>{l('仅当前会话', 'This session only')}</button>
                  <button type="button" role="menuitem" onClick={() => { attachScope.current = 'knowledge'; setAttachMenu(false); attachRef.current?.click() }}>{l('加入知识库', 'Add to knowledge')}</button>
                </div>}
              </div>
              <span className="wb-compose-hint">{l('附件或加入知识库', 'Attach or add to knowledge')}</span>
              <span className="wb-compose-spacer" aria-hidden="true" />
              <button type="button" className={`wb-send${running ? ' is-running' : ''}`} data-testid="agent-send"
                aria-label={running ? (stopping ? l('正在停止', 'Stopping') : l('停止本轮', 'Stop this turn')) : l('发送', 'Send')}
                title={running ? l('停止本轮', 'Stop this turn') : l('发送（Enter）', 'Send (Enter)')}
                disabled={running ? stopping || sending.current : !thread || !draft.trim()}
                onClick={() => void (running ? stopRun() : send())}>
                {running
                  ? <span className="wb-send-stop" aria-hidden="true" />
                  : <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M10 15V5m0 0-4 4m4-4 4 4" /></svg>}
              </button>
            </div>
            <div className="wb-compose-meta" data-testid="composer-meta">
              <span className={`wb-meta-status s-${statusKey}`} data-testid="composer-status">● {l(...statusText(statusKey))}</span>
              <span className="wb-meta-item">{l(`${turns} 轮`, `${turns} turns`)}</span>
              <span className="wb-meta-item">{l(`${steps} 工具调用`, `${steps} tool calls`)}</span>
              <span className="wb-meta-item">{formatTokens(totalTokens)}</span>
              {usage?.latency_p50_ms != null && <span className="wb-meta-item">P50 {Math.round(usage.latency_p50_ms)} ms</span>}
              {contextPercent != null && <span className="wb-meta-item">{l('上下文', 'Context')} {contextPercent}%</span>}
              <span className="wb-compose-spacer" aria-hidden="true" />
              <button type="button" className="wb-meta-model" onClick={() => { setView('resources'); setResourceTab('provider') }}
                title={l('打开模型设置', 'Open model settings')}>{model?.model ?? l('模型设置', 'Model')}</button>
            </div>
          </div>
        </footer>
      </>}

      {view === 'resources' && <>
        <div className="wb-resnav" role="tablist" aria-label={l('资源分类', 'Resource types')}>
          {([['knowledge', l('知识库', 'Knowledge')], ['skills', 'Skills'], ['assets', l('几何资产', 'Assets')], ['memory', l('记忆', 'Memory')], ['provider', l('模型设置', 'Provider')]] as const).map(([id, label]) => (
            <button key={id} role="tab" aria-selected={resourceTab === id} className={resourceTab === id ? 'is-active' : ''}
              data-testid={`wb-res-${id}`} onClick={() => setResourceTab(id)}>{label}</button>
          ))}
        </div>
        <div className="wb-resource">
          {resourceTab === 'knowledge' && <>
            <div className="wb-upload-row">
              <button className="wb-primary" data-testid="wb-upload-knowledge" onClick={() => pickFile('knowledge')}>{l('上传资料', 'Upload file')}</button>
              <span className="wb-note">{l('PDF、Markdown 或 TXT', 'PDF, Markdown or TXT')}</span>
            </div>
            <div className="wb-upload-row">
              <span className="wb-note" data-testid="wb-embedder">{l('嵌入模型', 'Embedder')}：{embedder ? `${embedder.provider} · ${embedder.dim}d` : '—'}</span>
              <button className="wb-ghost" onClick={async () => {
                if (!projectId) return
                try { await agent3.reindex(projectId); await refreshResources() }
                catch (caught) { setError(String(caught)) }
              }}>{l('重建索引', 'Reindex')}</button>
            </div>
            <div className="wb-row">
              <input value={query} onChange={(event) => setQuery(event.target.value)} aria-label={l('搜索资料', 'Search knowledge')}
                placeholder={l('搜索资料，例如 Sref…', 'Search, e.g. Sref…')} />
              <button className="wb-ghost" disabled={!query.trim()} onClick={async () => {
                if (!projectId) return
                try { const result = await agent3.search(projectId, query.trim()); setResource((current) => ({ ...current, knowledge: result.results })) }
                catch (caught) { setError(String(caught)) }
              }}>{l('检索', 'Search')}</button>
            </div>
            {resource.knowledge.length > 0 && <ul className="wb-list">
              {(resource.knowledge as any[]).map((item) => <li key={item.id ?? item.source_path}>
                <b>{String(item.source_path ?? item.path).split('/').pop()}</b>
                {item.page ? <span className="wb-note"> p.{item.page}</span> : null}
                <p>{String(item.text ?? '').slice(0, 180)}</p>
              </li>)}
            </ul>}
            <ul className="wb-list">
              {sources.map((item: any) => <li key={item.id}>
                <b className="wb-source-name">{String(item.path).split('/').pop()}</b>
                <div className="wb-source-meta">
                  <span className="wb-note">{l('版本', 'Version')} {item.generation} · {item.status}</span>
                  {item.project_id === 'reference' && <span className="wb-badge shared">{l('参考库', 'Reference')}</span>}
                  {item.status === 'active' && <button className="wb-ghost" onClick={() => setRemoveSource(item)}>{l('移除…', 'Remove…')}</button>}
                </div>
              </li>)}
              {!sources.length && <li className="wb-empty">{l('还没有资料。上传 PDF 或 Markdown 后即可检索。', 'No sources yet.')}</li>}
            </ul>
          </>}
          {resourceTab === 'skills' && <>
            <div className="wb-upload-row">
              <button className="wb-primary" data-testid="wb-upload-skill" onClick={() => pickFile('skill')}>{l('上传 Skill 包', 'Upload Skill')}</button>
              <span className="wb-note">{l('zip，包含 SKILL.md，仅 Python', 'zip with SKILL.md, Python only')}</span>
            </div>
            <ul className="wb-list">
              {(resource.skills as any[]).map((item) => <li key={item.id}>
                <b>{item.name}</b> <span className="wb-note">{item.version} · {item.state} · {item.digest}</span>
                {item.shared && <span className="wb-badge shared">{l('参考库', 'Reference')}</span>}
                <p>{(item.permissions ?? []).join(', ') || l('未声明工具', 'no tools declared')}</p>
                <div className="wb-actions">
                  <button className="wb-ghost" onClick={async () => {
                    if (!projectId) return
                    const result = await agent3.trialSkill(projectId, item.name)
                    setError(result.passed ? '' : l('夹具未通过', 'fixtures failed'))
                    await refreshResources()
                  }}>{l('试跑', 'Trial')}</button>
                  <button className="wb-primary" onClick={async () => {
                    if (!projectId) return
                    try { await agent3.enableSkill(projectId, item.name) } catch (caught) { setError(String(caught)) }
                    await refreshResources()
                  }}>{l('启用', 'Enable')}</button>
                  <button className="wb-ghost" onClick={async () => {
                    if (!projectId) return
                    await agent3.revokeSkill(projectId, item.name).catch((caught) => setError(String(caught)))
                    await refreshResources()
                  }}>{l('撤销', 'Revoke')}</button>
                </div>
              </li>)}
              {!resource.skills.length && <li className="wb-empty">{l('还没有 Skill', 'No skills yet')}</li>}
            </ul>
          </>}
          {resourceTab === 'assets' && <>
            <div className="wb-upload-row">
              <button className="wb-primary" data-testid="wb-upload-asset" onClick={() => pickFile('asset')}>{l('上传几何资产', 'Upload asset')}</button>
              <span className="wb-note">{l('.vsp3 或 .adb', '.vsp3 or .adb')}</span>
            </div>
            <button className="wb-ghost" onClick={async () => {
              if (!projectId) return
              try { await agent3.assetFromProject(projectId); await refreshResources() } catch (caught) { setError(String(caught)) }
            }}>{l('登记当前项目几何', 'Register current geometry')}</button>
            <ul className="wb-list">
              {(resource.assets as any[]).map((item) => <li key={item.id}><b>{item.name}</b> <span className="wb-note">r{item.revision} · {item.units}</span></li>)}
              {!resource.assets.length && <li className="wb-empty">{l('还没有几何资产', 'No assets yet')}</li>}
            </ul>
          </>}
          {resourceTab === 'memory' && <ul className="wb-list">
            {(resource.memory as any[]).map((item) => <li key={item.id}>
              <b>{item.kind}</b> <span className="wb-note">{item.status}</span>
              <p>{item.text}</p>
              {item.status === 'proposed' && <div className="wb-actions">
                <button className="wb-primary" onClick={async () => { await agent3.decideMemory(item.id, true); await refreshResources() }}>{l('记住', 'Keep')}</button>
                <button className="wb-ghost" onClick={async () => { await agent3.decideMemory(item.id, false); await refreshResources() }}>{l('忽略', 'Drop')}</button>
              </div>}
              {item.status === 'approved' && <button className="wb-ghost" onClick={async () => { await agent3.forgetMemory(item.id); await refreshResources() }}>{l('忘记', 'Forget')}</button>}
            </li>)}
            {!resource.memory.length && <li className="wb-empty">{l('还没有记忆', 'No memory yet')}</li>}
          </ul>}
          {resourceTab === 'provider' && <ProviderSettings l={l} projectId={projectId} onError={setError} />}
        </div>
      </>}

      {view === 'activity' && <>
        <div className="wb-activity-filter" role="group" aria-label={l('筛选活动', 'Filter activity')}>
          {([['all', l('全部', 'All')], ['tools', l('工具', 'Tools')], ['approvals', l('审批', 'Approvals')], ['errors', l('错误', 'Errors')]] as const).map(([id, label]) => (
            <button key={id} className={activityFilter === id ? 'is-active' : ''} aria-pressed={activityFilter === id}
              onClick={() => setActivityFilter(id)}>{label}</button>
          ))}
        </div>
        <div className="wb-activity">
          {filteredActivity.map((event) => <div key={event.seq} className="wb-activity-row">
            <span className="wb-note">#{event.seq}</span>
            <b>{event.type}</b>
            <span>{event.type === 'tool_call' ? `${(event.payload as any).tool} ${fmtArgs((event.payload as any).args ?? {})}` : String((event.payload as any).summary ?? (event.payload as any).content ?? (event.payload as any).message ?? '').slice(0, 140)}</span>
          </div>)}
          {!filteredActivity.length && <p className="wb-empty">{l('没有符合筛选的事件', 'No matching events')}</p>}
        </div>
      </>}

      {upload && <div className="wb-modal-backdrop" onPointerDown={() => upload.phase !== 'uploading' && setUpload(null)}>
        <div className="wb-modal" role="dialog" aria-modal="true" aria-label={l('上传资源', 'Upload resource')} onPointerDown={(event) => event.stopPropagation()}>
          <h3>{upload.kind === 'knowledge' ? l('上传知识库资料', 'Upload knowledge') : upload.kind === 'skill' ? l('上传 Skill 包', 'Upload Skill') : l('上传几何资产', 'Upload asset')}</h3>
          <p className="wb-upload-file">{upload.file.name}</p>
          <p className={`wb-upload-phase ${upload.phase}`} role="status">
            {upload.phase === 'ready' && l('准备上传', 'Ready')}
            {upload.phase === 'uploading' && l('正在上传…', 'Uploading…')}
            {upload.phase === 'done' && l('处理完成，资源已可用', 'Done, resource is ready')}
            {upload.phase === 'failed' && l('上传失败', 'Upload failed')}
          </p>
          {upload.message && <p className="wb-error">{upload.message}</p>}
          <div className="wb-actions">
            {upload.phase === 'ready' && <button className="wb-primary" onClick={() => void startUpload(upload.file, upload.kind)}>{l('上传文件', 'Upload')}</button>}
            {upload.phase === 'failed' && <button className="wb-primary" onClick={() => void startUpload(upload.file, upload.kind)}>{l('重试上传', 'Retry')}</button>}
            <button className="wb-ghost" disabled={upload.phase === 'uploading'} onClick={() => setUpload(null)}>{l('关闭', 'Close')}</button>
          </div>
        </div>
      </div>}

      {removeSource && <div className="wb-modal-backdrop" onPointerDown={() => setRemoveSource(null)}>
        <div className="wb-modal" role="dialog" aria-modal="true" aria-label={l('移除资料', 'Remove source')} onPointerDown={(event) => event.stopPropagation()}>
          <h3>{l('移除知识库资料？', 'Remove this source?')}</h3>
          <p>{removeSource.project_id === 'reference'
            ? l('这是参考库资料：移除后所有项目都无法再检索它。', 'Reference library source: removing it hides it from every project.')
            : l('移除后，这个文件不会再出现在检索结果里。', 'It will no longer appear in search results.')}</p>
          <p className="wb-upload-file">{String(removeSource.path).split('/').pop()}</p>
          <div className="wb-actions">
            <button className="wb-ghost" onClick={() => setRemoveSource(null)}>{l('保留资料', 'Keep')}</button>
            <button className="wb-primary" onClick={async () => {
              await agent3.removeSource(removeSource.id)
              setRemoveSource(null)
              if (projectId) setSources(await agent3.sources(projectId).catch(() => []))
            }}>{l('移除资料', 'Remove')}</button>
          </div>
        </div>
      </div>}
    </section>
  )
}
