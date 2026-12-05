import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useLocale } from '../../i18n'
import { useAgent } from '../store'
import { AgentHttpError } from '../httpClient'
import { saveConnection, storedConnection } from '../connectionStorage'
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
import { AGENT_EVENT_TYPES, EPHEMERAL_SSE_EVENTS, type EphemeralSseEvent } from './eventTypes'
import { bufferStreamingDraft, type StreamingDraft } from './streaming'
import { THREAD_KEY, type TurnDelivery } from './presentation'
import { buildTranscript } from './transcript'
import { useAgentLauncher } from './launcher'
import { useAgentResources } from './useAgentResources'
import { captureBrowserContext } from './browserContext'
import { useReasoning } from './reasoning'
import { modelStepTokens } from './trace'
import { useWorkspaceFiles } from '../../workspace/store'
import { workspaceMutationPaths } from './delivery'
import { MAX_PENDING_DELIVERIES, MAX_TRACKED_CURSORS, boundThreadEvents, mergeThreadEvents, setBoundedThreadEntry } from './eventBounds'
export { MAX_THREAD_EVENTS, MAX_TRACKED_CURSORS, MAX_PENDING_DELIVERIES } from './eventBounds'

export function useAgentThread({
  docked = false,
  onApprovalCount,
}: {
  docked?: boolean
  onApprovalCount?: (count: number) => void
}) {
  const open = docked
  const connected = useAgent((s) => s.connected)
  const model = useAgent((s) => s.model)
  const projectId = useAgent((s) => s.projectId)
  const connect = useAgent((s) => s.connect)
  const zh = useLocale((s) => s.locale) === 'zh'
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

  // Echo the sent text immediately; the thread event replaces it a moment later.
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
  const pendingVisible =
    pendingUser &&
    !pendingUser.failed &&
    pendingUser.threadId === thread?.id &&
    !events.some(
      (event) =>
        event.type === 'user_message' && event.payload.client_message_id === pendingUser.id,
    )
  const decided = new Set(
    events
      .filter((event) => event.type === 'approval_decided')
      .map((event) => event.payload.approval_id),
  )
  const pendingCount = events.filter(
    (event) => event.type === 'approval_requested' && !decided.has(event.payload.approval_id),
  ).length
  useEffect(() => {
    onApprovalCount?.(pendingCount)
  }, [onApprovalCount, pendingCount])
  const launch = useAgentLauncher(state => state.pending)
  useEffect(() => {
    if (!launch) return
    setView('chat')
    setDraft(current => current.trim() ? current : launch.text)
    useAgentLauncher.getState().consume(launch.seq)
  }, [launch])

  // Cursors are per thread: a new thread starts at sequence 1, so carrying the
  // previous thread's number would make the server skip every live event.
  const cursors = useRef(new Map<string, number>())
  const cursorFor = (threadId: string) => cursors.current.get(threadId) ?? 0
  const [connectionRevision, setConnectionRevision] = useState(0)
  const merge = useCallback((threadId: string, fresh: A3Event[]) => {
    if (activeThreadId.current !== threadId) return
    setEvents(current => mergeThreadEvents(threadId, current, fresh))
  }, [])
  const confirmDelivery = (event: A3Event) => {
    const pending = deliveries.current.get(event.thread_id)
    if (event.type !== 'user_message' || !pending || event.payload.client_message_id !== pending.id)
      return
    deliveries.current.delete(event.thread_id)
    setPendingUser((current) => (current?.id === pending.id ? null : current))
    if (pending.failed && activeThreadId.current === event.thread_id) {
      // A late SSE echo can arrive after we restored the draft on network error.
      // Clear that exact draft, but do not discard a newly edited message.
      setDraft((current) => (current === pending.text ? '' : current))
      setAttachments((current) =>
        current.filter((item) => !pending.attachmentIds.includes(item.attachment_id)),
      )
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
    setTotalTokens(history.reduce((total, event) => total + (event.type === 'model_step' ? modelStepTokens(event.payload) : 0), 0))
    setThread(next)
    setRunActive(next.status === 'running' || next.status === 'active' || next.status === 'queued')
    const latestTask = [...history].reverse().find((event) => event.type === 'task_progress')
      ?.payload.task as A3Task | undefined
    setTask(latestTask && latestTask.thread_id === next.id ? latestTask : null)
    const answers: Record<string, A3QuestionAnswer> = {}
    retained
      .filter((event) => event.type === 'question_answered')
      .forEach((event) => {
        const payload = event.payload as {
          question_id?: string
          answer?: A3QuestionAnswer
        }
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
    void agent3
      .engineeringTask(threadId)
      .then((result) => {
        if (activeThreadId.current !== threadId) return
        setTask((current) =>
          current &&
          result.task &&
          Date.parse(current.updated_at) > Date.parse(result.task.updated_at)
            ? current
            : result.task,
        )
      })
      .catch(() => undefined)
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
    }).catch((caught) => {
      if (!cancelled) setError(caught instanceof Error ? caught.message : String(caught))
    })
    return () => { cancelled = true }
  }, [open, connected, projectId, connectionRevision])
  useEffect(() => {
    const threadId = thread?.id
    if (!open || !threadId) return
    const generation = threadGeneration.current
    let closed = false
    const active = () =>
      !closed && activeThreadId.current === threadId && threadGeneration.current === generation
    let source: EventSource | undefined
    let retry: number | undefined
    const liveDraft = bufferStreamingDraft(threadId, setStreamingDraft)
    const ephemeralHandler = (raw: MessageEvent) => {
      if (!active()) return
      try {
        liveDraft.onEphemeral(raw.type as EphemeralSseEvent, JSON.parse(raw.data))
      } catch {
        /* ignore malformed */
      }
    }
    const handler = (raw: MessageEvent) => {
      try {
        const event = JSON.parse(raw.data) as A3Event
        if (
          !active() ||
          event.thread_id !== threadId ||
          !Number.isSafeInteger(event.seq) ||
          event.seq <= cursorFor(threadId)
        )
          return
        setBoundedThreadEntry(cursors.current, threadId, event.seq, MAX_TRACKED_CURSORS, threadId)
        liveDraft.onDurable(event)
        if (event.type === 'tool_result') {
          const paths = workspaceMutationPaths(event.payload)
          if (paths) void useWorkspaceFiles.getState().refreshFromAgent(paths)
          const tool = String(event.payload.tool ?? '')
          if (tool === 'design_ledger' || tool.startsWith('ledger_')) void refreshLedger()
        }
        if (event.type === 'user_message') confirmDelivery(event)
        if (event.type === 'model_step') setTotalTokens(total => total + modelStepTokens(event.payload))
        if (event.type === 'memory_proposed') void refreshMemory()
        if (event.type === 'error') setRunActive(false)
        else if (event.type === 'task_progress') {
          const nextTask = (event.payload as { task?: A3Task }).task
          if (nextTask && nextTask.thread_id === threadId) setTask(nextTask)
        } else if (event.type === 'question_requested') {
          setRunActive(false)
          setThread((current) =>
            current?.id === threadId
              ? { ...current, status: 'waiting_question', last_seq: event.seq }
              : current,
          )
        } else if (event.type === 'question_answered') {
          const payload = event.payload as {
            question_id?: string
            answer?: A3QuestionAnswer
          }
          if (payload.question_id && payload.answer)
            setAnsweredQuestions((current) => ({
              ...current,
              [payload.question_id!]: payload.answer!,
            }))
        } else if (event.type === 'task_suspended') {
          setRunActive(false)
          setThread(current => current?.id === threadId
            ? { ...current, status: String(event.payload.status ?? 'paused'), last_seq: event.seq } : current)
          setTask((current) =>
            current ? { ...current, status: String(event.payload.status ?? 'paused') } : current,
          )
        } else if (event.type === 'run_state') {
          const status = String(event.payload.status ?? '')
          const nextStatus =
            status === 'queued' || status === 'resumed'
              ? 'running'
              : status === 'cancelled'
                ? 'paused'
                : status
          if (
            [
              'running',
              'active',
              'waiting_approval',
              'waiting_question',
              'waiting_browser',
              'idle',
              'failed',
              'paused',
              'stopped',
              'completed',
              'blocked',
            ].includes(nextStatus)
          ) {
            setRunActive(nextStatus === 'running' || nextStatus === 'active')
            setThread((current) =>
              current?.id === threadId
                ? { ...current, status: nextStatus, last_seq: event.seq }
                : current,
            )
            setTask((current) => {
              if (!current) return current
              // A new turn must not resurrect the previous turn's finished plan.
              if (
                nextStatus === 'running' &&
                ['completed', 'stopped', 'blocked'].includes(current.status)
              )
                return null
              if (
                nextStatus === 'idle' &&
                ['completed', 'stopped', 'blocked'].includes(current.status)
              )
                return { ...current, status: current.status }
              return { ...current, status: nextStatus }
            })
          }
        }
        merge(threadId, [event])
      } catch {
        /* ignore malformed */
      }
    }
    const subscribe = () => {
      if (!active()) return
      const stream = new EventSource(agent3.streamUrl(threadId, cursorFor(threadId)))
      source = stream
      AGENT_EVENT_TYPES.forEach((type) => stream.addEventListener(type, handler as EventListener))
      EPHEMERAL_SSE_EVENTS.forEach((type) => stream.addEventListener(type, ephemeralHandler as EventListener))
      stream.onerror = () => {
        // `error` is also an application SSE event. Only network errors reconnect.
        if (stream.readyState === EventSource.OPEN || !active()) return
        stream.close()
        liveDraft.clear()
        window.clearTimeout(retry)
        // EventSource hides HTTP status. Check the record before reconnecting so
        // a server reset cannot leave this page polling a deleted thread forever.
        void agent3.thread(threadId).then(loaded => {
          if (!active()) return
          merge(threadId, loaded.events)
          setThread(current => current?.id === threadId && current.last_seq <= loaded.thread.last_seq ? loaded.thread : current)
          if (cursorFor(threadId) <= loaded.thread.last_seq) {
            setRunActive(['running', 'active', 'queued'].includes(loaded.thread.status))
            const latestTask = loaded.events.findLast(event => event.type === 'task_progress')?.payload.task as A3Task | undefined
            if (latestTask?.thread_id === threadId) {
              setTask(current => current?.id === latestTask.id && (current.version ?? 0) > (latestTask.version ?? 0)
                ? current : latestTask)
            }
          }
        }).catch(async (caught) => {
          if (!active() || !(caught instanceof AgentHttpError) || caught.status !== 404) return
          if (storedConnection(THREAD_KEY) === threadId) saveConnection(THREAD_KEY, null)
          await useAgent.getState().refresh()
          if (!active()) return
          activeThreadId.current = null
          setThread(null)
          setEvents([])
          setTask(null)
          setRunActive(false)
          setConnectionRevision((current) => current + 1)
        }).finally(() => {
          if (active()) retry = window.setTimeout(subscribe, 1500)
        })
      }
    }
    subscribe()
    return () => {
      closed = true
      liveDraft.clear()
      source?.close()
      window.clearTimeout(retry)
    }
  }, [open, thread?.id, merge, refreshMemory])
  const loadThreads = useCallback(async () => {
    if (!projectId) return
    try {
      setThreads(await agent3.threads(projectId))
    } catch {
      setThreads([])
    }
  }, [projectId])
  const switchThread = async (next: A3Thread) => {
    if (activeThreadId.current === next.id || sending.current) return
    setDraft('')
    setAttachments([])
    setAttachMenu(false)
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
    } catch {
      /* the stream still starts at zero and can replay history */
    }
    void loadThreads()
  }
  const newThread = async () => {
    if (!projectId || sending.current || busy) return
    setBusy(true)
    try {
      const created = await agent3.createThread(projectId, l('新会话', 'New thread'))
      await switchThread(created)
      setView('chat')
    } catch {
      setError(l('会话创建失败', 'Could not create thread'))
    } finally {
      setBusy(false)
    }
  }
  const renameThread = async (target: A3Thread, title: string) => {
    const trimmed = title.trim()
    if (!trimmed || trimmed === target.title) return
    const updated = await agent3.rename(target.id, trimmed)
    setThread(current => current?.id === updated.id ? updated : current)
    await loadThreads()
  }
  const deleteThread = async (target: A3Thread) => {
    if (!window.confirm(l(`删除「${target.title}」？`, `Delete “${target.title}”?`))) return
    try {
      await agent3.remove(target.id)
      const remaining = await agent3.threads(projectId ?? '')
      setThreads(remaining)
      if (activeThreadId.current !== target.id) return
      saveConnection(THREAD_KEY, null)
      if (remaining.length) await switchThread(remaining[0])
      else if (projectId) await switchThread(await agent3.createThread(projectId, l('新会话', 'New thread')))
    } catch {
      setError(l('会话删除失败', 'Could not delete thread'))
    }
  }
  const resumeRun = async () => {
    if (!thread || busy) return
    const { id } = thread
    const cursor = cursorFor(id)
    setBusy(true)
    try {
      await agent3.resume(id)
      setThread(current => current?.id === id && cursorFor(id) === cursor
        ? { ...current, status: 'running' } : current)
    } catch (caught) {
      if (activeThreadId.current === id) setError(String(caught))
    } finally {
      setBusy(false)
    }
  }
  const stopRunWithMode = async (mode: 'pause' | 'stop' = 'stop') => {
    if (!thread) return
    try {
      const result = await agent3.stop(thread.id, mode)
      if (activeThreadId.current !== thread.id) return
      setStopping(result.status === 'stopping')
      setRunActive(false)
      setThread((current) =>
        current ? { ...current, status: 'paused' } : current,
      )
      setTask((current) =>
        current ? { ...current, status: mode === 'pause' ? 'paused' : 'stopped' } : current,
      )
      // The worker aborts the model call; the stream reports the cancelled run.
      window.setTimeout(() => setStopping(false), 8000)
    } catch (caught) {
      setError(String(caught))
    }
  }
  const stopRun = () => stopRunWithMode('stop')
  useEffect(() => {
    if (open) void loadThreads()
  }, [open, loadThreads, thread?.id])

  const send = async () => {
    const text = draft.trim()
    if (!text || !thread || sending.current || runActive || busy) return
    const threadId = thread.id
    const prior = deliveries.current.get(threadId)
    const attachmentIds = attachments.map((item) => item.attachment_id)
    const id =
      prior?.failed &&
      prior.text === text &&
      prior.attachmentIds.length === attachmentIds.length &&
      prior.attachmentIds.every((item, index) => item === attachmentIds[index])
        ? prior.id
        : crypto.randomUUID()
    const effort = prior?.id === id ? prior.effort : useReasoning.getState().effort
    const delivery: TurnDelivery = { id, threadId, text, attachmentIds, failed: false, effort }
    setBoundedThreadEntry(deliveries.current, threadId, delivery, MAX_PENDING_DELIVERIES, activeThreadId.current)
    sending.current = true
    setDraft('')
    setAtBottom(true)
    setPendingUser(delivery)
    setBusy(true)
    setRunActive(true)
    setError('')
    const cursor = cursorFor(threadId)
    setSendError(undefined)
    try {
      delivery.uiContext = prior?.id === id ? prior.uiContext : await captureBrowserContext()
      const { message: confirmed, status } = await agent3.turn(threadId, text, id, attachmentIds, delivery.uiContext, effort)
      // Do not advance the stream cursor from the POST receipt: earlier events may
      // still be in flight. The stream will replay and deduplicate this same event.
      if (confirmed) {
        confirmDelivery(confirmed)
        merge(threadId, [confirmed])
      }
      if (cursorFor(threadId) === cursor && !['queued', 'running'].includes(status))
        setRunActive(false)
      setAttachments((current) =>
        current.filter((item) => !attachmentIds.includes(item.attachment_id)),
      )
    } catch (caught) {
      // If SSE already confirmed the send (even if its POST reply was lost), don't
      // put the same text back into the composer or reset the live run state.
      if (deliveries.current.get(threadId)?.id !== id) {
        setAttachments((current) =>
          current.filter((item) => !attachmentIds.includes(item.attachment_id)),
        )
        return
      }
      const failed = { ...delivery, failed: true }
      setBoundedThreadEntry(deliveries.current, threadId, failed, MAX_PENDING_DELIVERIES, activeThreadId.current)
      setRunActive(false)
      setPendingUser(failed)
      setDraft((current) => current || text)
      setError(caught instanceof Error ? caught.message : String(caught))
      setSendError(caught)
    } finally {
      sending.current = false
      setBusy(false)
    }
  }

  // All questions of one paused turn must be answered before the Agent resumes,
  // so they are collected and submitted as one batch.
  const answerQuestions = async (
    batch: Array<{ question: A3Question; answer: A3QuestionAnswer }>,
  ) => {
    const pending = batch.filter(({ question }) => !answeredQuestions[question.question_id])
    if (!pending.length) return
    setBusy(true)
    try {
      for (const { question, answer } of pending) {
        await agent3.answerQuestion(question.question_id, answer)
        setAnsweredQuestions((current) => ({
          ...current,
          [question.question_id]: answer,
        }))
      }
      setTask((current) =>
        current && current.status === 'waiting_question'
          ? { ...current, status: 'running' }
          : current,
      )
      setRunActive(true)
    } finally {
      setBusy(false)
    }
  }
  const decide = async (
    approvalId: string,
    approved: boolean,
    scope: 'once' | 'thread' | 'project' = 'once',
  ) => {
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
  const pickAttachment = (scope: 'session' | 'knowledge') => {
    attachScope.current = scope
    if (attachRef.current) {
      attachRef.current.value = ''
      attachRef.current.click()
    }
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
    if (!active) {
      setError(l('请先打开一个会话', 'Open a session first'))
      return
    }
    if (attachScope.current === 'knowledge' && projectId) {
      for (const file of Array.from(files)) await startUpload(file, 'knowledge')
      return
    }
    try {
      const results = await Promise.all(
        Array.from(files).map((file) => agent3.attach(active.id, file)),
      )
      if (activeThreadId.current === active.id) setAttachments((current) => [...current, ...results])
      setAttachMenu(false)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught))
    }
  }
  /** Every question raised by one paused turn, de-duplicated and in emit order. */
  const questionGroup = (event: A3Event): A3Question[] => {
    const same = events.filter(
      (item) =>
        item.type === 'question_requested' &&
        (event.run_id ? item.run_id === event.run_id : item.seq === event.seq),
    )
    const seen = new Set<string>()
    const group: A3Question[] = []
    for (const item of same.length ? same : [event]) {
      const payload = item.payload as unknown as A3Question
      if (!payload?.question_id || !Array.isArray(payload.options) || seen.has(payload.question_id))
        continue
      seen.add(payload.question_id)
      group.push(payload)
    }
    return group
  }
  const running =
    runActive ||
    busy ||
    thread?.status === 'running' ||
    thread?.status === 'active' ||
    thread?.status === 'queued'

  // The dock follows the live turn: a finished task leaves a clean composer instead of a
  // stale "in progress" panel, and an idle thread never claims the run is still going.
  const dockableTask =
    task &&
    (task.status === 'running' ||
      task.status === 'active' ||
      task.status === 'queued' ||
      task.status === 'waiting_approval' ||
      task.status === 'waiting_question' ||
      task.status === 'waiting_browser' ||
      (task.status === 'paused' && thread?.status !== 'idle') ||
      (task.status === 'stopped' && thread?.status !== 'idle'))
      ? task
      : null
  const statusKey = running ? 'running' : (thread?.status ?? 'idle')
  const turns = events.filter((event) => event.type === 'user_message').length
  const steps = events.filter((event) => event.type === 'tool_call').length
  return {
    ...resources,
    connected,
    model,
    projectId,
    l,
    thread,
    threads,
    events,
    setEvents,
    task,
    answeredQuestions,
    transcript,
    streamingDraft,
    draft,
    setDraft,
    busy,
    error,
    sendError,
    setError,
    view,
    setView,
    settingsTab,
    setSettingsTab,
    connect,
    attachments,
    setAttachments,
    attachMenu,
    setAttachMenu,
    atBottom,
    setAtBottom,
    streamRef,
    attachRef,
    pickAttachment,
    stopping,
    pendingUser,
    sending,
    pendingVisible,
    decided,
    cursorFor,
    switchThread,
    newThread,
    renameThread,
    deleteThread,
    resumeRun,
    stopRunWithMode,
    stopRun,
    send,
    answerQuestions,
    decide,
    onAttachChosen,
    questionGroup,
    running,
    dockableTask,
    statusKey,
    turns,
    steps,
    totalTokens,
    docked,
  }
}
export type AgentThreadController = ReturnType<typeof useAgentThread>
