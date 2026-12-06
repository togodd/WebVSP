/** Imperative thread lifecycle, turn sending, approvals, questions, and attachment actions. */
import type { Dispatch, MutableRefObject, SetStateAction } from 'react'
import { saveConnection } from '../connectionStorage'
import {
  agent3,
  type A3Attachment,
  type A3Event,
  type A3Question,
  type A3QuestionAnswer,
  type A3Task,
  type A3Thread,
} from './api3'
import { captureBrowserContext } from './browserContext'
import { MAX_PENDING_DELIVERIES, setBoundedThreadEntry } from './eventBounds'
import { THREAD_KEY, type TurnDelivery } from './presentation'
import { useReasoning } from './reasoning'

export interface ThreadActionDeps {
  projectId: string | null
  thread: A3Thread | null
  draft: string
  attachments: A3Attachment[]
  answeredQuestions: Record<string, A3QuestionAnswer>
  runActive: boolean
  busy: boolean
  l: (cn: string, en: string) => string
  activeThreadId: MutableRefObject<string | null>
  threadGeneration: MutableRefObject<number>
  sending: MutableRefObject<boolean>
  deliveries: MutableRefObject<Map<string, TurnDelivery>>
  attachRef: MutableRefObject<HTMLInputElement | null>
  attachScope: MutableRefObject<'session' | 'knowledge'>
  cursorFor: (threadId: string) => number
  selectThread: (next: A3Thread, history?: A3Event[]) => void
  merge: (threadId: string, fresh: A3Event[]) => void
  confirmDelivery: (event: A3Event) => void
  loadThreads: () => Promise<void>
  startUpload: (file: File, kind: 'knowledge') => Promise<void>
  setThread: Dispatch<SetStateAction<A3Thread | null>>
  setThreads: Dispatch<SetStateAction<A3Thread[]>>
  setDraft: Dispatch<SetStateAction<string>>
  setAttachments: Dispatch<SetStateAction<A3Attachment[]>>
  setAttachMenu: Dispatch<SetStateAction<boolean>>
  setAtBottom: Dispatch<SetStateAction<boolean>>
  setPendingUser: Dispatch<SetStateAction<TurnDelivery | null>>
  setBusy: Dispatch<SetStateAction<boolean>>
  setRunActive: Dispatch<SetStateAction<boolean>>
  setStopping: Dispatch<SetStateAction<boolean>>
  setTask: Dispatch<SetStateAction<A3Task | null>>
  setAnsweredQuestions: Dispatch<SetStateAction<Record<string, A3QuestionAnswer>>>
  setError: Dispatch<SetStateAction<string>>
  setSendError: Dispatch<SetStateAction<unknown>>
  setView: Dispatch<SetStateAction<'chat' | 'ledger' | 'trace' | 'resources' | 'settings'>>
}

export function createThreadActions(d: ThreadActionDeps) {
  const switchThread = async (next: A3Thread) => {
    if (d.activeThreadId.current === next.id || d.sending.current) return
    d.setDraft('')
    d.setAttachments([])
    d.setAttachMenu(false)
    d.selectThread(next)
    const generation = d.threadGeneration.current
    localStorage.setItem(THREAD_KEY, next.id)
    try {
      const loaded = await agent3.thread(next.id)
      if (generation === d.threadGeneration.current) {
        loaded.events.forEach(d.confirmDelivery)
        d.merge(next.id, loaded.events)
      }
    } catch {
      /* the stream still starts at zero and can replay history */
    }
    void d.loadThreads()
  }

  const newThread = async () => {
    if (!d.projectId || d.sending.current || d.busy) return
    d.setBusy(true)
    try {
      const created = await agent3.createThread(d.projectId, d.l('新会话', 'New thread'))
      await switchThread(created)
      d.setView('chat')
    } catch {
      d.setError(d.l('会话创建失败', 'Could not create thread'))
    } finally {
      d.setBusy(false)
    }
  }

  const renameThread = async (target: A3Thread, title: string) => {
    const trimmed = title.trim()
    if (!trimmed || trimmed === target.title) return
    const updated = await agent3.rename(target.id, trimmed)
    d.setThread(cur => cur?.id === updated.id ? updated : cur)
    await d.loadThreads()
  }

  const deleteThread = async (target: A3Thread) => {
    if (!window.confirm(d.l(`删除「${target.title}」？`, `Delete “${target.title}”?`))) return
    try {
      await agent3.remove(target.id)
      const remaining = await agent3.threads(d.projectId ?? '')
      d.setThreads(remaining)
      if (d.activeThreadId.current !== target.id) return
      saveConnection(THREAD_KEY, null)
      if (remaining.length) await switchThread(remaining[0])
      else if (d.projectId) await switchThread(await agent3.createThread(d.projectId, d.l('新会话', 'New thread')))
    } catch {
      d.setError(d.l('会话删除失败', 'Could not delete thread'))
    }
  }

  const resumeRun = async () => {
    if (!d.thread || d.busy) return
    const { id } = d.thread
    const cursor = d.cursorFor(id)
    d.setBusy(true)
    try {
      await agent3.resume(id)
      d.setThread(cur => cur?.id === id && d.cursorFor(id) === cursor ? { ...cur, status: 'running' } : cur)
    } catch (caught) {
      if (d.activeThreadId.current === id) d.setError(String(caught))
    } finally {
      d.setBusy(false)
    }
  }

  const stopRunWithMode = async (mode: 'pause' | 'stop' = 'stop') => {
    if (!d.thread) return
    try {
      const result = await agent3.stop(d.thread.id, mode)
      if (d.activeThreadId.current !== d.thread.id) return
      d.setStopping(result.status === 'stopping')
      d.setRunActive(false)
      d.setThread(cur => cur ? { ...cur, status: 'paused' } : cur)
      d.setTask(cur => cur ? { ...cur, status: mode === 'pause' ? 'paused' : 'stopped' } : cur)
      window.setTimeout(() => d.setStopping(false), 8000)
    } catch (caught) {
      d.setError(String(caught))
    }
  }

  const send = async () => {
    const text = d.draft.trim()
    if (!text || !d.thread || d.sending.current || d.runActive || d.busy) return
    const threadId = d.thread.id
    const prior = d.deliveries.current.get(threadId)
    const attachmentIds = d.attachments.map(item => item.attachment_id)
    const id =
      prior?.failed &&
      prior.text === text &&
      prior.attachmentIds.length === attachmentIds.length &&
      prior.attachmentIds.every((item, idx) => item === attachmentIds[idx])
        ? prior.id
        : crypto.randomUUID()
    const effort = prior?.id === id ? prior.effort : useReasoning.getState().effort
    const delivery: TurnDelivery = { id, threadId, text, attachmentIds, failed: false, effort }
    setBoundedThreadEntry(d.deliveries.current, threadId, delivery, MAX_PENDING_DELIVERIES, d.activeThreadId.current)
    d.sending.current = true
    d.setDraft('')
    d.setAtBottom(true)
    d.setPendingUser(delivery)
    d.setBusy(true)
    d.setRunActive(true)
    d.setError('')
    const cursor = d.cursorFor(threadId)
    d.setSendError(undefined)
    try {
      delivery.uiContext = prior?.id === id ? prior.uiContext : await captureBrowserContext()
      const { message: confirmed, status } = await agent3.turn(threadId, text, id, attachmentIds, delivery.uiContext, effort)
      if (confirmed) {
        d.confirmDelivery(confirmed)
        d.merge(threadId, [confirmed])
      }
      if (d.cursorFor(threadId) === cursor && !['queued', 'running'].includes(status)) d.setRunActive(false)
      d.setAttachments(cur => cur.filter(item => !attachmentIds.includes(item.attachment_id)))
    } catch (caught) {
      if (d.deliveries.current.get(threadId)?.id !== id) {
        d.setAttachments(cur => cur.filter(item => !attachmentIds.includes(item.attachment_id)))
        return
      }
      const failed = { ...delivery, failed: true }
      setBoundedThreadEntry(d.deliveries.current, threadId, failed, MAX_PENDING_DELIVERIES, d.activeThreadId.current)
      d.setRunActive(false)
      d.setPendingUser(failed)
      d.setDraft(cur => cur || text)
      d.setError(caught instanceof Error ? caught.message : String(caught))
      d.setSendError(caught)
    } finally {
      d.sending.current = false
      d.setBusy(false)
    }
  }

  const answerQuestions = async (batch: Array<{ question: A3Question; answer: A3QuestionAnswer }>) => {
    const pending = batch.filter(({ question }) => !d.answeredQuestions[question.question_id])
    if (!pending.length) return
    d.setBusy(true)
    try {
      for (const { question, answer } of pending) {
        await agent3.answerQuestion(question.question_id, answer)
        d.setAnsweredQuestions(cur => ({ ...cur, [question.question_id]: answer }))
      }
      d.setTask(cur => cur && cur.status === 'waiting_question' ? { ...cur, status: 'running' } : cur)
      d.setRunActive(true)
    } finally {
      d.setBusy(false)
    }
  }

  const decide = async (approvalId: string, approved: boolean, scope: 'once' | 'thread' | 'project' = 'once') => {
    d.setBusy(true)
    try {
      await agent3.decide(approvalId, approved, scope)
    } catch (caught) {
      d.setError(caught instanceof Error ? caught.message : String(caught))
    } finally {
      d.setBusy(false)
    }
  }

  const pickAttachment = (scope: 'session' | 'knowledge') => {
    d.attachScope.current = scope
    if (d.attachRef.current) {
      d.attachRef.current.value = ''
      d.attachRef.current.click()
    }
  }

  const onAttachChosen = async (files?: FileList | null) => {
    if (!files?.length) return
    let active = d.thread
    if (!active && d.projectId) {
      active = await agent3.createThread(d.projectId, d.l('工程会话', 'Engineering thread'))
      await switchThread(active)
    }
    if (!active) {
      d.setError(d.l('请先打开一个会话', 'Open a session first'))
      return
    }
    if (d.attachScope.current === 'knowledge' && d.projectId) {
      for (const file of Array.from(files)) await d.startUpload(file, 'knowledge')
      return
    }
    try {
      const results = await Promise.all(Array.from(files).map(file => agent3.attach(active.id, file)))
      if (d.activeThreadId.current === active.id) d.setAttachments(cur => [...cur, ...results])
      d.setAttachMenu(false)
    } catch (caught) {
      d.setError(caught instanceof Error ? caught.message : String(caught))
    }
  }

  return {
    switchThread,
    newThread,
    renameThread,
    deleteThread,
    resumeRun,
    stopRunWithMode,
    stopRun: () => stopRunWithMode('stop'),
    send,
    answerQuestions,
    decide,
    pickAttachment,
    onAttachChosen,
  }
}
