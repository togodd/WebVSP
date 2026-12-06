import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useLocale } from '../../i18n'
import { useAgent } from '../store'
import { ensureThread } from './threadConnection'
import {
  agent3,
  type A3Attachment,
  type A3Event,
  type A3Question,
  type A3QuestionAnswer,
  type A3Task,
  type A3Thread,
} from './api3'
import type { StreamingDraft } from './streaming'
import type { TurnDelivery } from './presentation'
import { buildTranscript } from './transcript'
import { useAgentLauncher } from './launcher'
import { useAgentResources } from './useAgentResources'
import { modelStepTokens } from './trace'
import { MAX_TRACKED_CURSORS, boundThreadEvents, mergeThreadEvents, setBoundedThreadEntry } from './eventBounds'
import { subscribeThreadStream } from './threadStream'
import { createThreadActions } from './threadActions'
import { syncManualEditBaseline } from './manualEditDiff'
import { useStore } from '../../store'
export { MAX_THREAD_EVENTS, MAX_TRACKED_CURSORS, MAX_PENDING_DELIVERIES } from './eventBounds'

export function useAgentThread({
  docked = false,
  onApprovalCount,
}: {
  docked?: boolean
  onApprovalCount?: (count: number) => void
}) {
  const open = docked
  const connected = useAgent(s => s.connected)
  const model = useAgent(s => s.model)
  const projectId = useAgent(s => s.projectId)
  const connect = useAgent(s => s.connect)
  const zh = useLocale(s => s.locale) === 'zh'
  const l = (cn: string, en: string) => (zh ? cn : en)
  const [thread, setThread] = useState<A3Thread | null>(null)
  const [threads, setThreads] = useState<A3Thread[]>([])
  const [totalTokens, setTotalTokens] = useState(0)
  const [events, setEvents] = useState<A3Event[]>([])
  const [task, setTask] = useState<A3Task | null>(null)
  const [answeredQuestions, setAnsweredQuestions] = useState<Record<string, A3QuestionAnswer>>({})
  const transcript = useMemo(() => buildTranscript(events), [events])
  const [draft, setDraft] = useState('')
  const [streamingDraft, setStreamingDraft] = useState<StreamingDraft | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [sendError, setSendError] = useState<unknown>()
  const [view, setView] = useState<'chat' | 'ledger' | 'trace' | 'resources' | 'settings'>('chat')
  const [settingsTab, setSettingsTab] = useState<'llm' | 'embedder' | 'permissions'>('llm')
  const resources = useAgentResources(projectId, open, view)
  const { startUpload, refreshMemory, refreshLedger } = resources
  const [attachments, setAttachments] = useState<A3Attachment[]>([])
  const [attachMenu, setAttachMenu] = useState(false)
  const [atBottom, setAtBottom] = useState(true)
  const streamRef = useRef<HTMLDivElement>(null)
  const attachRef = useRef<HTMLInputElement>(null)
  const attachScope = useRef<'session' | 'knowledge'>('session')
  const [stopping, setStopping] = useState(false)
  const [runActive, setRunActive] = useState(false)

  const [pendingUser, setPendingUser] = useState<TurnDelivery | null>(null)
  const deliveries = useRef(new Map<string, TurnDelivery>())
  const deliveryProject = useRef(projectId)
  useEffect(() => {
    if (deliveryProject.current === projectId) return
    deliveryProject.current = projectId
    deliveries.current.clear()
  }, [projectId])

  const activeThreadId = useRef<string | null>(null)
  const threadGeneration = useRef(0)
  const sending = useRef(false)
  const cursors = useRef(new Map<string, number>())
  const cursorFor = (threadId: string) => cursors.current.get(threadId) ?? 0
  const [connectionRevision, setConnectionRevision] = useState(0)

  const pendingVisible =
    pendingUser &&
    !pendingUser.failed &&
    pendingUser.threadId === thread?.id &&
    !events.some(ev => ev.type === 'user_message' && ev.payload.client_message_id === pendingUser.id)
  const decided = new Set(
    events.filter(ev => ev.type === 'approval_decided').map(ev => ev.payload.approval_id),
  )
  const pendingCount = events.filter(
    ev => ev.type === 'approval_requested' && !decided.has(ev.payload.approval_id),
  ).length
  useEffect(() => {
    onApprovalCount?.(pendingCount)
  }, [onApprovalCount, pendingCount])

  const launch = useAgentLauncher(state => state.pending)
  useEffect(() => {
    if (!launch) return
    setView('chat')
    setDraft(cur => (cur.trim() ? cur : launch.text))
    useAgentLauncher.getState().consume(launch.seq)
  }, [launch])

  const merge = useCallback((threadId: string, fresh: A3Event[]) => {
    if (activeThreadId.current !== threadId) return
    setEvents(cur => mergeThreadEvents(threadId, cur, fresh))
  }, [])

  const confirmDelivery = (event: A3Event) => {
    const pending = deliveries.current.get(event.thread_id)
    if (event.type !== 'user_message' || !pending || event.payload.client_message_id !== pending.id) return
    deliveries.current.delete(event.thread_id)
    setPendingUser(cur => (cur?.id === pending.id ? null : cur))
    if (pending.failed && activeThreadId.current === event.thread_id) {
      setDraft(cur => (cur === pending.text ? '' : cur))
      setAttachments(cur => cur.filter(item => !pending.attachmentIds.includes(item.attachment_id)))
    }
  }

  const selectThread = (next: A3Thread, history: A3Event[] = []) => {
    setSendError(undefined)
    setStreamingDraft(null)
    threadGeneration.current++
    activeThreadId.current = next.id
    setBoundedThreadEntry(cursors.current, next.id, history.at(-1)?.seq ?? 0, MAX_TRACKED_CURSORS, next.id)
    const retained = boundThreadEvents(history)
    setEvents(retained)
    setTotalTokens(history.reduce((sum, ev) => sum + (ev.type === 'model_step' ? modelStepTokens(ev.payload) : 0), 0))
    setThread(next)
    setRunActive(next.status === 'running' || next.status === 'active' || next.status === 'queued')
    const latestTask = [...history].reverse().find(ev => ev.type === 'task_progress')?.payload.task as A3Task | undefined
    setTask(latestTask && latestTask.thread_id === next.id ? latestTask : null)
    const answers: Record<string, A3QuestionAnswer> = {}
    retained.filter(ev => ev.type === 'question_answered').forEach(ev => {
      const payload = ev.payload as { question_id?: string; answer?: A3QuestionAnswer }
      if (payload.question_id && payload.answer) answers[payload.question_id] = payload.answer
    })
    setAnsweredQuestions(answers)
    history.forEach(confirmDelivery)
    setPendingUser(deliveries.current.get(next.id) ?? null)
    setAtBottom(true)
  }

  useEffect(() => {
    const threadId = thread?.id
    if (!open || !threadId) return
    void agent3.engineeringTask(threadId).then(result => {
      if (activeThreadId.current !== threadId) return
      setTask(cur =>
        cur && result.task && Date.parse(cur.updated_at) > Date.parse(result.task.updated_at) ? cur : result.task,
      )
    }).catch(() => undefined)
  }, [open, thread?.id])

  useEffect(() => {
    if (!atBottom) return
    const element = streamRef.current
    if (element) element.scrollTop = element.scrollHeight
  }, [events.length, pendingVisible, atBottom, view])

  useEffect(() => {
    if (open && !connected) void connect()
  }, [open, connected, connect])

  useEffect(() => {
    if (!open || !connected || !projectId) return
    let cancelled = false
    activeThreadId.current = null
    threadGeneration.current++
    void Promise.resolve().then(async () => {
      if (cancelled) return
      setThread(null)
      setStreamingDraft(null)
      setEvents([])
      setTask(null)
      setRunActive(false)
      const loaded = await ensureThread(projectId)
      if (cancelled) return
      selectThread(loaded.thread, loaded.events)
      setThreads(loaded.threads)
      setError('')
    }).catch(caught => {
      if (!cancelled) setError(caught instanceof Error ? caught.message : String(caught))
    })
    return () => { cancelled = true }
  }, [open, connected, projectId, connectionRevision])

  const modelEpoch = useStore(s => s.tree?.modelEpoch)
  useEffect(() => {
    if (open && modelEpoch) void syncManualEditBaseline()
  }, [open, modelEpoch, thread?.id])

  useEffect(() => {
    const threadId = thread?.id
    if (!open || !threadId) return
    return subscribeThreadStream({
      threadId,
      generation: threadGeneration.current,
      activeThreadId,
      threadGeneration,
      cursors,
      cursorFor,
      merge,
      confirmDelivery,
      refreshMemory,
      refreshLedger,
      onLiveModelApplied: () => { void syncManualEditBaseline() },
      setStreamingDraft,
      setTotalTokens,
      setRunActive,
      setThread,
      setEvents,
      setTask,
      setAnsweredQuestions,
      setConnectionRevision,
    })
  }, [open, thread?.id, merge, refreshMemory, refreshLedger])

  const loadThreads = useCallback(async () => {
    if (!projectId) return
    try {
      setThreads(await agent3.threads(projectId))
    } catch {
      setThreads([])
    }
  }, [projectId])

  useEffect(() => {
    if (open) void loadThreads()
  }, [open, loadThreads, thread?.id])

  const actions = createThreadActions({
    projectId, thread, draft, attachments, answeredQuestions, runActive, busy, l,
    activeThreadId, threadGeneration, sending, deliveries, attachRef, attachScope,
    cursorFor, selectThread, merge, confirmDelivery, loadThreads, startUpload,
    setThread, setThreads, setDraft, setAttachments, setAttachMenu, setAtBottom,
    setPendingUser, setBusy, setRunActive, setStopping, setTask, setAnsweredQuestions,
    setError, setSendError, setView,
  })

  const questionGroup = (event: A3Event): A3Question[] => {
    const same = events.filter(
      item => item.type === 'question_requested' && (event.run_id ? item.run_id === event.run_id : item.seq === event.seq),
    )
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

  const running =
    runActive || busy || thread?.status === 'running' || thread?.status === 'active' || thread?.status === 'queued'
  const dockableTask =
    task && (
      ['running', 'active', 'queued', 'waiting_approval', 'waiting_question', 'waiting_browser'].includes(task.status) ||
      ((task.status === 'paused' || task.status === 'stopped') && thread?.status !== 'idle')
    ) ? task : null
  const statusKey = running ? 'running' : (thread?.status ?? 'idle')
  const turns = events.filter(ev => ev.type === 'user_message').length
  const steps = events.filter(ev => ev.type === 'tool_call').length

  return {
    ...resources,
    connected, model, projectId, l, thread, threads, events, setEvents, task,
    answeredQuestions, transcript, streamingDraft, draft, setDraft, busy, error,
    sendError, setError, view, setView, settingsTab, setSettingsTab, connect,
    attachments, setAttachments, attachMenu, setAttachMenu, atBottom, setAtBottom,
    streamRef, attachRef, stopping, pendingUser, sending, pendingVisible, decided,
    cursorFor, questionGroup, running, dockableTask, statusKey, turns, steps,
    totalTokens, docked,
    ...actions,
  }
}
export type AgentThreadController = ReturnType<typeof useAgentThread>
