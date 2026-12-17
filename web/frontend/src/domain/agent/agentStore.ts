/**
 * Domain Agent Store:
 * Owns threads, cursor-deduplicated durable events, optimistic Q&A with rollback,
 * pending approvals (Contract B), and runtime error classification.
 * Delegates SSE lifecycle to `agentStream.ts` and side-effects/telemetry to `agentSideEffects.ts`.
 */
import { create } from 'zustand'
import { AgentHttpError } from '../../agent/httpClient'
import { randomUuid } from '../../lib/crypto'
import { saveConnection, storedConnection, THREAD_KEY, threadKeyForProject } from '../../agent/connectionStorage'
import { useAgent } from '../../agent/store'
import {
  agent3,
  type A3Attachment,
  type A3Event,
  type A3Question,
  type A3QuestionAnswer,
  type A3Task,
  type A3Thread,
  type ProviderCatalogItem,
} from '../../agent/workbench/api3'
import { captureBrowserContext } from '../../agent/workbench/browserContext'
import {
  parseThreadReasoningEffort,
  type ThreadReasoningEffort,
} from '../../agent/workbench/reasoning'
import type { StreamingDraft } from '../../agent/workbench/streaming'
import { t } from '../../i18n'
import { asRecord } from '../../lib/records'
import { bindEffectThread } from '../../agent/effectGuard'
import { cancelPendingLiveSync, flushWorkspaceSync } from '../../agent/liveSync'
import { cancelPendingCandidatePreview } from '../../kernel/transport/candidateArtifacts'
import {
  classifyRuntimeErrorCode,
  decideApprovalWithReason,
} from '../../kernel/transport/contractAdapter'
import { syncManualBaseline } from '../relay/relayStore'
import { useStore } from '../../store'
import {
  buildDraftCapturePatch,
  fetchHydratedTelemetry,
  foldToolProgressEntry,
  inspectEventSideEffects,
} from './agentSideEffects'
import { createAgentStreamController } from './agentStream'
import {
  DEFAULT_CONTEXT_BUDGET,
  deriveFromEvents,
  emptyTelemetry,
  mergeTelemetry,
  pruneToolProgress,
  type ActiveToolStep,
  type AgentRuntimeError,
  type ModelStepTelemetry,
  type PartialStopText,
  type PendingApproval,
  type ReasoningSnapshot,
  type ThreadTelemetry,
  type ToolProgressEntry,
} from './eventDerivation'

export type {
  ActiveToolStep,
  AgentRuntimeError,
  ModelStepTelemetry,
  PartialStopText,
  PendingApproval,
  ReasoningSnapshot,
  ThreadTelemetry,
  ToolProgressEntry,
}

const MAX_STORED_EVENTS = 600

function toRuntimeError(err: unknown): AgentRuntimeError {
  let code: string | undefined
  if (err instanceof AgentHttpError && err.detail && typeof err.detail === 'object' && 'code' in err.detail) {
    const raw = (err.detail as { code?: unknown }).code
    if (typeof raw === 'string' && raw) code = raw
  }
  return {
    code,
    message: err instanceof Error ? err.message : String(err),
    kind: classifyRuntimeErrorCode(err),
  }
}

interface AgentStoreState {
  threads: A3Thread[]
  activeThreadId: string | null
  composerDrafts: Record<string, string>
  setComposerDraft: (thread: string, text: string) => void
  events: A3Event[]
  lastSeq: number
  optimisticUserText: string | null
  optimisticAnswers: Record<string, A3QuestionAnswer>
  streaming: StreamingDraft | null
  reasoningSnapshots: ReasoningSnapshot[]
  partialStopTexts: PartialStopText[]
  toolProgressByCallId: Record<string, ToolProgressEntry>
  activeToolsById: Record<string, ActiveToolStep>
  activeTool: ActiveToolStep | null
  task: A3Task | null
  runActive: boolean
  stopping: boolean
  sseConnected: boolean
  loadingThread: boolean
  pendingApprovals: PendingApproval[]
  pendingQuestions: A3Question[]
  lastError: AgentRuntimeError | null
  attachments: A3Attachment[]
  providers: ProviderCatalogItem[]
  providersLoaded: boolean
  modelSwitching: boolean
  telemetry: ThreadTelemetry

  loadProviders: () => Promise<ProviderCatalogItem[]>
  updateThreadModel: (
    providerId: string,
    modelId: string,
    target?: { expectedThreadId?: string | null; expectedProjectId?: string | null },
  ) => Promise<boolean>
  updateThreadReasoning: (effort: ThreadReasoningEffort) => Promise<boolean>
  resetForProjectSwitch: () => void
  loadThreads: (projectId: string) => Promise<void>
  selectThread: (threadId: string) => Promise<void>
  createThread: (projectId: string, title?: string) => Promise<A3Thread | null>
  renameThread: (threadId: string, title: string) => Promise<boolean>
  deleteThread: (threadId: string) => Promise<boolean>
  sendTurn: (text: string) => Promise<boolean>
  stopRun: (mode?: 'pause' | 'stop') => Promise<void>
  resumeRun: () => Promise<void>
  decideApproval: (
    approvalId: string,
    approved: boolean,
    scope?: 'once' | 'thread' | 'project',
    reason?: string,
  ) => Promise<void>
  answerQuestion: (questionId: string, answer: A3QuestionAnswer) => Promise<void>
  attachFile: (file: File) => Promise<void>
  removeAttachment: (id: string) => void
  clearError: () => void
  reconnectStream: () => void
  disconnect: () => void
}

let loadThreadsGen = 0
let selectThreadGen = 0
let loadProvidersGen = 0
let sendTurnToken = 0
let sendTurnInFlight = false
let evictedUpToSeq = 0

interface ThreadSyncVersion {
  meta: number
  usage: number
}
const threadSyncVersions = new Map<string, ThreadSyncVersion>()

function readThreadSyncVersion(threadId: string): ThreadSyncVersion {
  const cur = threadSyncVersions.get(threadId)
  return cur ? { meta: cur.meta, usage: cur.usage } : { meta: 0, usage: 0 }
}

function bumpThreadSyncVersion(threadId: string, scope: 'meta' | 'all'): ThreadSyncVersion {
  const prev = readThreadSyncVersion(threadId)
  const next: ThreadSyncVersion = {
    meta: prev.meta + 1,
    usage: scope === 'all' ? prev.usage + 1 : prev.usage,
  }
  threadSyncVersions.set(threadId, next)
  return next
}

function emptyThreadContent(contextBudget?: number) {
  return {
    events: [] as A3Event[],
    lastSeq: 0,
    optimisticUserText: null as string | null,
    optimisticAnswers: {} as Record<string, A3QuestionAnswer>,
    streaming: null as StreamingDraft | null,
    reasoningSnapshots: [] as ReasoningSnapshot[],
    partialStopTexts: [] as PartialStopText[],
    toolProgressByCallId: {} as Record<string, ToolProgressEntry>,
    activeToolsById: {} as Record<string, ActiveToolStep>,
    activeTool: null as ActiveToolStep | null,
    task: null as A3Task | null,
    runActive: false,
    stopping: false,
    pendingApprovals: [] as PendingApproval[],
    pendingQuestions: [] as A3Question[],
    lastError: null as AgentRuntimeError | null,
    attachments: [] as A3Attachment[],
    ...(contextBudget !== undefined ? { telemetry: emptyTelemetry(contextBudget) } : {}),
  }
}

export const useAgentStore = create<AgentStoreState>((set, get) => {
  const appendEvents = (incoming: A3Event[]) => {
    if (!incoming.length) return
    const state = get()
    const current = state.events
    const seen = new Set(current.map((e) => e.seq))
    const merged = [...current]
    const nextProgress = { ...state.toolProgressByCallId }
    let nextOptAnswers = state.optimisticAnswers
    let maxSeq = state.lastSeq
    const projectId = useAgent.getState().projectId
    let sawUserMessage = false
    let progressChanged = false

    for (const ev of incoming) {
      if (ev.seq > maxSeq) maxSeq = ev.seq
      const p = asRecord(ev.payload)

      if (ev.type === 'tool_progress') {
        const entry = foldToolProgressEntry(ev, nextProgress, state.activeToolsById)
        nextProgress[entry.callId] = entry
        progressChanged = true
        continue
      }

      if (ev.seq <= evictedUpToSeq || seen.has(ev.seq)) continue
      seen.add(ev.seq)
      merged.push(ev)
      if (ev.type === 'user_message') sawUserMessage = true
      if (ev.type === 'question_answered') {
        const qid = String(p.question_id ?? p.id ?? '')
        if (qid && nextOptAnswers[qid]) {
          const copy = { ...nextOptAnswers }
          delete copy[qid]
          nextOptAnswers = copy
        }
      }
      inspectEventSideEffects(ev, projectId, true)
    }

    if (merged.length === current.length && !progressChanged && maxSeq === state.lastSeq) return

    merged.sort((a, b) => a.seq - b.seq)
    let bounded = merged
    if (merged.length > MAX_STORED_EVENTS) {
      const cut = merged.length - MAX_STORED_EVENTS
      evictedUpToSeq = Math.max(evictedUpToSeq, merged[cut - 1].seq)
      bounded = merged.slice(cut)
    }
    const derived = deriveFromEvents(bounded, nextProgress, nextOptAnswers)
    // Preserve optimistic runActive across user_message / approval_decided / question_answered
    // that arrive before the backend's `run_state: running` SSE frame.
    const incomingSetsRunState = incoming.some((ev) => {
      if (
        ev.type === 'approval_requested' ||
        ev.type === 'question_requested' ||
        ev.type === 'task_suspended' ||
        ev.type === 'error'
      ) {
        return true
      }
      if (ev.type === 'run_state') {
        const st = asRecord(ev.payload).status
        return typeof st === 'string' && st.trim().length > 0
      }
      return false
    })
    const prevRunActive = state.runActive
    const hasPendingInterrupt = derived.approvals.length > 0 || derived.questions.length > 0
    const nextRunActive =
      derived.runActive || (prevRunActive && !incomingSetsRunState && !hasPendingInterrupt)
    const boundedProgress = pruneToolProgress(nextProgress, derived.activeToolsById)
    if (!nextRunActive) stream.clearStopReconcile()

    const cumulative = mergeTelemetry(bounded, state.telemetry.contextBudget)
    let liveLastPromptTokens = state.telemetry.lastPromptTokens
    let liveModel = state.telemetry.model
    for (const ev of incoming) {
      if (ev.type === 'checkpoint') {
        liveLastPromptTokens = 0
      } else if (ev.type === 'model_step') {
        const p = asRecord(ev.payload)
        const pt =
          typeof p.prompt_tokens === 'number' && Number.isFinite(p.prompt_tokens) && p.prompt_tokens > 0
            ? Math.round(p.prompt_tokens)
            : 0
        if (pt > 0) liveLastPromptTokens = pt
        if (!liveModel && typeof p.title === 'string' && p.title && p.title !== 'LLM') {
          liveModel = p.title
        }
      }
    }
    set({
      events: bounded,
      lastSeq: maxSeq,
      ...(sawUserMessage ? { optimisticUserText: null } : {}),
      optimisticAnswers: nextOptAnswers,
      toolProgressByCallId: boundedProgress,
      pendingApprovals: derived.approvals,
      pendingQuestions: derived.questions,
      runActive: nextRunActive,
      stopping: nextRunActive ? get().stopping : false,
      lastError: derived.lastError,
      activeToolsById: derived.activeToolsById,
      activeTool: derived.activeTool,
      task: derived.task,
      telemetry: {
        ...cumulative,
        model: liveModel,
        lastPromptTokens: liveLastPromptTokens,
        contextBudget: state.telemetry.contextBudget,
        promptTokens: Math.max(cumulative.promptTokens, state.telemetry.promptTokens),
        completionTokens: Math.max(cumulative.completionTokens, state.telemetry.completionTokens),
        cachedTokens: Math.max(cumulative.cachedTokens, state.telemetry.cachedTokens),
        stepCount: Math.max(cumulative.stepCount, state.telemetry.stepCount),
      },
    })
    if (prevRunActive && !nextRunActive && state.activeThreadId) {
      const tid = state.activeThreadId
      const endVer = readThreadSyncVersion(tid)
      void fetchHydratedTelemetry(tid, useAgent.getState().projectId, get().events, get().telemetry.contextBudget).then(
        (hydrated) => {
          if (get().activeThreadId !== tid || readThreadSyncVersion(tid).usage !== endVer.usage) return
          bumpThreadSyncVersion(tid, 'all')
          const curThread = get().threads.find((item) => item.id === tid)
          set({
            telemetry: {
              ...hydrated,
              model: curThread?.resolved_model_id || curThread?.model_id || hydrated.model,
            },
          })
        },
      )
    }
  }

  const stream = createAgentStreamController({
    getActiveThreadId: () => get().activeThreadId,
    getLastSeq: () => get().lastSeq,
    isRunActive: () => get().runActive,
    isStopping: () => get().stopping,
    onConnectedChange: (sseConnected) => set({ sseConnected }),
    onStreamingChange: (streaming) => set({ streaming }),
    onBeforeDraftClear: (draft, trigger) => {
      const patch = buildDraftCapturePatch(draft, trigger, get())
      if (patch) set(patch)
    },
    onDurableEvents: appendEvents,
    onTerminalReconcile: () => set({ runActive: false, stopping: false, activeToolsById: {}, activeTool: null }),
    onStopReconcileError: () => set({ stopping: false }),
  })

  return {
    threads: [],
    activeThreadId: null,
    composerDrafts: {},
    setComposerDraft: (thread, text) => {
      const composerDrafts = { ...get().composerDrafts }
      if (text) composerDrafts[thread] = text
      else delete composerDrafts[thread]
      set({ composerDrafts })
    },
    sseConnected: false,
    loadingThread: false,
    providers: [],
    providersLoaded: false,
    modelSwitching: false,
    telemetry: emptyTelemetry(),
    ...emptyThreadContent(),

    loadProviders: async () => {
      const provGen = ++loadProvidersGen
      const startTid = get().activeThreadId
      const startVer = startTid ? readThreadSyncVersion(startTid) : null
      try {
        const list = await agent3.providers()
        if (provGen !== loadProvidersGen) return get().providers
        set({ providers: list, providersLoaded: true })
        // Refresh active thread metadata AND thread-scoped /usage together under the single
        // per-thread sync version so gateway URL/window changes reset stale prompt tokens and
        // never race against overlapping refreshes, selectThread(), or model PATCH commits.
        const tid = get().activeThreadId
        if (tid) {
          if (get().modelSwitching) return list
          if (tid === startTid && startVer && readThreadSyncVersion(tid).meta !== startVer.meta) return list
          const readVer = readThreadSyncVersion(tid)
          const activePid = useAgent.getState().projectId
          void Promise.all([
            agent3.thread(tid),
            activePid ? Promise.resolve(agent3.usage(activePid, tid)).catch(() => null) : Promise.resolve(null),
          ])
            .then(([{ thread }, usageRes]) => {
              if (
                provGen !== loadProvidersGen ||
                get().activeThreadId !== tid ||
                readThreadSyncVersion(tid).meta !== readVer.meta
              ) {
                return
              }
              bumpThreadSyncVersion(tid, 'all')
              set((s) => ({
                threads: s.threads.map((item) => (item.id === tid ? thread : item)),
                telemetry: {
                  ...s.telemetry,
                  contextBudget: thread.context_budget || usageRes?.context_budget || s.telemetry.contextBudget,
                  model: thread.resolved_model_id || thread.model_id || s.telemetry.model,
                  ...(typeof usageRes?.last_prompt_tokens === 'number'
                    ? { lastPromptTokens: usageRes.last_prompt_tokens }
                    : {}),
                },
              }))
            })
            .catch(() => {})
        }
        return list
      } catch {
        return get().providers
      }
    },

    updateThreadModel: async (providerId, modelId, target) => {
      const tid = target?.expectedThreadId ?? get().activeThreadId
      const currentProjectId = useAgent.getState().projectId
      if (
        !tid ||
        get().activeThreadId !== tid ||
        (target?.expectedProjectId !== undefined && target.expectedProjectId !== currentProjectId) ||
        get().runActive ||
        get().stopping ||
        get().modelSwitching
      ) {
        return false
      }
      const prevThreads = get().threads
      const prevTelemetry = get().telemetry
      const mutVer = bumpThreadSyncVersion(tid, 'all')
      set({ modelSwitching: true, lastError: null })
      try {
        const updated = await agent3.updateThread(tid, {
          provider_id: providerId,
          model_id: modelId,
        })
        if (
          get().activeThreadId !== tid ||
          useAgent.getState().projectId !== currentProjectId ||
          readThreadSyncVersion(tid).meta !== mutVer.meta
        ) {
          return true
        }
        // Bump again on commit so any read started mid-PATCH is discarded.
        bumpThreadSyncVersion(tid, 'all')
        const prevThread = prevThreads.find((item) => item.id === tid)
        const prevPid = prevThread?.resolved_provider_id ?? prevThread?.provider_id ?? null
        const nextPid = updated.resolved_provider_id ?? updated.provider_id ?? null
        const prevMid = prevThread?.resolved_model_id ?? prevThread?.model_id ?? null
        const nextMid = updated.resolved_model_id ?? updated.model_id ?? null
        const modelChanged = prevPid !== nextPid || prevMid !== nextMid
        set((s) => ({
          threads: s.threads.map((item) => (item.id === tid ? updated : item)),
          telemetry: {
            ...s.telemetry,
            contextBudget: updated.context_budget || s.telemetry.contextBudget,
            model: updated.resolved_model_id || updated.model_id || s.telemetry.model,
            ...(modelChanged ? { lastPromptTokens: 0 } : {}),
          },
        }))
        return true
      } catch (err) {
        if (get().activeThreadId === tid && readThreadSyncVersion(tid).meta === mutVer.meta) {
          set({
            threads: prevThreads,
            telemetry: prevTelemetry,
            lastError: toRuntimeError(err),
          })
        }
        return false
      } finally {
        set({ modelSwitching: false })
      }
    },

    updateThreadReasoning: async (effort) => {
      const tid = get().activeThreadId
      if (!tid || get().runActive || get().stopping || get().modelSwitching) return false
      const prevThreads = get().threads
      const mutVer = bumpThreadSyncVersion(tid, 'meta')
      set({ modelSwitching: true, lastError: null })
      try {
        const updated = await agent3.updateThread(tid, { reasoning_effort: effort })
        if (get().activeThreadId !== tid || readThreadSyncVersion(tid).meta !== mutVer.meta) return true
        bumpThreadSyncVersion(tid, 'meta')
        set((s) => ({
          threads: s.threads.map((item) => (item.id === tid ? updated : item)),
        }))
        return true
      } catch (err) {
        if (get().activeThreadId === tid && readThreadSyncVersion(tid).meta === mutVer.meta) {
          set({
            threads: prevThreads,
            lastError: toRuntimeError(err),
          })
        }
        return false
      } finally {
        set({ modelSwitching: false })
      }
    },

    resetForProjectSwitch: () => {
      ++loadThreadsGen
      ++selectThreadGen
      ++loadProvidersGen
      ++sendTurnToken
      sendTurnInFlight = false
      evictedUpToSeq = 0
      threadSyncVersions.clear()
      stream.close()
      cancelPendingCandidatePreview()
      cancelPendingLiveSync()
      set({
        threads: [],
        composerDrafts: {},
        activeThreadId: null,
        loadingThread: false,
        ...emptyThreadContent(DEFAULT_CONTEXT_BUDGET),
      })
    },

    loadThreads: async (projectId) => {
      if (!projectId) return
      const gen = ++loadThreadsGen
      try {
        const threads = await agent3.threads(projectId)
        if (gen !== loadThreadsGen || useAgent.getState().projectId !== projectId) return
        set({ threads })
        const current = get().activeThreadId
        if (current && threads.some((t) => t.id === current)) return
        const savedTid = storedConnection(threadKeyForProject(projectId))
        const preferred = savedTid ? threads.find((t) => t.id === savedTid) : null
        if (preferred) {
          await get().selectThread(preferred.id)
        } else if (threads.length > 0) {
          await get().selectThread(threads[0].id)
        } else {
          const created = await get().createThread(projectId, t('copilot.defaultThreadTitle'))
          if (gen !== loadThreadsGen || useAgent.getState().projectId !== projectId) return
          if (created) await get().selectThread(created.id)
        }
      } catch (err) {
        if (gen !== loadThreadsGen || useAgent.getState().projectId !== projectId) return
        set({ lastError: { message: err instanceof Error ? err.message : String(err), kind: classifyRuntimeErrorCode(err) } })
      }
    },

    selectThread: async (threadId) => {
      const gen = ++selectThreadGen
      evictedUpToSeq = 0
      stream.close()
      cancelPendingCandidatePreview()
      cancelPendingLiveSync()
      const activeProjectId = useAgent.getState().projectId
      saveConnection(THREAD_KEY, threadId)
      if (activeProjectId) saveConnection(threadKeyForProject(activeProjectId), threadId)
      // Carry text typed during startup into the first connected thread.
      const composerDrafts = { ...get().composerDrafts }
      if (composerDrafts[''] && !composerDrafts[threadId]) {
        composerDrafts[threadId] = composerDrafts['']
        delete composerDrafts['']
      }
      set({
        composerDrafts,
        activeThreadId: threadId,
        loadingThread: true,
        ...emptyThreadContent(get().telemetry.contextBudget),
      })
      try {
        const activePid = useAgent.getState().projectId
        const startVer = readThreadSyncVersion(threadId)
        const [{ thread, events }, taskRes, traceRes, usageRes] = await Promise.all([
          agent3.thread(threadId),
          agent3.engineeringTask(threadId).catch(() => ({ task: null })),
          agent3.trace(threadId).catch(() => null),
          activePid ? agent3.usage(activePid, threadId).catch(() => null) : Promise.resolve(null),
        ])
        if (gen !== selectThreadGen || get().activeThreadId !== threadId) return
        const sorted = [...events].sort((a, b) => a.seq - b.seq)
        const maxSeq = sorted.at(-1)?.seq ?? 0
        const progressMap: Record<string, ToolProgressEntry> = {}
        const durableNonProgress: A3Event[] = []
        for (const ev of sorted) {
          if (ev.type === 'tool_progress') {
            const entry = foldToolProgressEntry(ev, progressMap, undefined, Date.parse(ev.created_at) || Date.now())
            progressMap[entry.callId] = entry
          } else {
            durableNonProgress.push(ev)
          }
        }
        let bounded = durableNonProgress
        if (durableNonProgress.length > MAX_STORED_EVENTS) {
          const cut = durableNonProgress.length - MAX_STORED_EVENTS
          evictedUpToSeq = durableNonProgress[cut - 1].seq
          bounded = durableNonProgress.slice(cut)
        }
        const projectId = useAgent.getState().projectId
        for (const ev of bounded.slice(-24)) {
          inspectEventSideEffects(ev, projectId, false)
        }
        const derived = deriveFromEvents(bounded, progressMap, {})
        const budget = thread.context_budget || usageRes?.context_budget || DEFAULT_CONTEXT_BUDGET
        const telemetry = mergeTelemetry(
          bounded,
          budget,
          traceRes
            ? {
                prompt: traceRes.summary.prompt_tokens,
                completion: traceRes.summary.completion_tokens,
                cached: traceRes.summary.cached_tokens,
                steps: traceRes.summary.step_count,
              }
            : undefined,
        )
        // Live context fill comes strictly from thread-scoped `/usage?thread_id=...`,
        // never from stale historical `model_step` events belonging to previous models.
        telemetry.lastPromptTokens = typeof usageRes?.last_prompt_tokens === 'number' ? usageRes.last_prompt_tokens : 0
        if (thread.resolved_model_id || thread.model_id) {
          telemetry.model = thread.resolved_model_id || thread.model_id || telemetry.model
        }
        set((s) => {
          const curVer = readThreadSyncVersion(thread.id)
          const keepExistingMeta = curVer.meta !== startVer.meta
          const keepExistingUsage = curVer.usage !== startVer.usage
          if (!keepExistingMeta) {
            bumpThreadSyncVersion(thread.id, keepExistingUsage ? 'meta' : 'all')
          }
          const existingThread = keepExistingMeta ? s.threads.find((item) => item.id === thread.id) : undefined
          const effectiveThread = existingThread ?? thread
          const effectiveTelemetry = keepExistingUsage
            ? {
                ...telemetry,
                contextBudget: existingThread?.context_budget || s.telemetry.contextBudget,
                model: existingThread?.resolved_model_id || existingThread?.model_id || s.telemetry.model,
                lastPromptTokens: s.telemetry.lastPromptTokens,
              }
            : {
                ...telemetry,
                contextBudget: effectiveThread.context_budget || telemetry.contextBudget,
                model: effectiveThread.resolved_model_id || effectiveThread.model_id || telemetry.model,
              }
          return {
            threads: s.threads.map((item) => (item.id === thread.id ? effectiveThread : item)),
            events: bounded,
            lastSeq: maxSeq,
            toolProgressByCallId: progressMap,
            task: taskRes.task ?? derived.task,
            pendingApprovals: derived.approvals,
            pendingQuestions: derived.questions,
            runActive: derived.runActive,
            lastError: derived.lastError,
            activeToolsById: derived.activeToolsById,
            activeTool: derived.activeTool,
            telemetry: effectiveTelemetry,
            loadingThread: false,
          }
        })
        stream.open(threadId, maxSeq)
      } catch (err) {
        if (gen !== selectThreadGen || get().activeThreadId !== threadId) return
        set({
          loadingThread: false,
          lastError: { message: err instanceof Error ? err.message : String(err), kind: classifyRuntimeErrorCode(err) },
        })
      }
    },

    createThread: async (projectId, title) => {
      if (!projectId) return null
      try {
        const created = await agent3.createThread(projectId, title ?? t('copilot.newThreadTitle'))
        set((s) => ({ threads: [created, ...s.threads.filter((t) => t.id !== created.id)] }))
        return created
      } catch (err) {
        set({ lastError: { message: err instanceof Error ? err.message : String(err), kind: classifyRuntimeErrorCode(err) } })
        return null
      }
    },

    renameThread: async (threadId, title) => {
      const trimmed = title.trim()
      if (!trimmed) return false
      const mutVer = bumpThreadSyncVersion(threadId, 'meta')
      try {
        const updated = await agent3.rename(threadId, trimmed)
        if (readThreadSyncVersion(threadId).meta !== mutVer.meta) return true
        bumpThreadSyncVersion(threadId, 'meta')
        set((s) => ({ threads: s.threads.map((t) => (t.id === threadId ? updated : t)), lastError: null }))
        return true
      } catch (err) {
        set({ lastError: { message: err instanceof Error ? err.message : String(err), kind: classifyRuntimeErrorCode(err) } })
        return false
      }
    },

    deleteThread: async (threadId) => {
      try {
        await agent3.remove(threadId)
        const remaining = get().threads.filter((t) => t.id !== threadId)
        get().setComposerDraft(threadId, '')
        set({ threads: remaining, lastError: null })
        if (get().activeThreadId === threadId) {
          if (remaining[0]) {
            await get().selectThread(remaining[0].id)
          } else {
            stream.close()
            cancelPendingCandidatePreview()
            set({ activeThreadId: null, ...emptyThreadContent() })
          }
        }
        return true
      } catch (err) {
        set({ lastError: { message: err instanceof Error ? err.message : String(err), kind: classifyRuntimeErrorCode(err) } })
        return false
      }
    },

    sendTurn: async (rawText) => {
      const trimmed = rawText.trim()
      if (!trimmed || sendTurnInFlight || get().runActive || get().stopping || get().modelSwitching) return false
      const myToken = ++sendTurnToken
      sendTurnInFlight = true
      try {
        const { projectId } = useAgent.getState()
        let threadId = get().activeThreadId
        if (!threadId && projectId) {
          const created = await get().createThread(projectId)
          if (!created || sendTurnToken !== myToken) return false
          threadId = created.id
          await get().selectThread(threadId)
          if (sendTurnToken !== myToken) return false
        }
        if (!threadId) return false

        // Pinned parameters travel in structured `ui_context.pinned_parms` and are enforced by v5 governance.
        const finalText = trimmed
        const attachmentIds = get().attachments.map((a) => a.attachment_id)
        const clientMessageId = randomUuid()

        stream.clearStopReconcile()
        set({ runActive: true, stopping: false, lastError: null, optimisticUserText: trimmed })
        try {
          const preTreeRev = useStore.getState().tree?.rev
          const preValuesRev = useStore.getState().valuesRev
          const [uiContext] = await Promise.all([
            captureBrowserContext(projectId).catch(() => undefined),
            flushWorkspaceSync(projectId, 3500).catch(() => {}),
          ])
          if (sendTurnToken !== myToken || get().activeThreadId !== threadId) return false
          const activeThread = get().threads.find((item) => item.id === threadId)
          const threadEffort = parseThreadReasoningEffort(activeThread?.reasoning_effort)
          const curStore = useStore.getState()
          const curTree = curStore.tree
          const browserContext = curTree
            ? {
                model_revision: Math.max(0, Number(curTree.rev ?? 0)),
                ...(curTree.modelEpoch ? { model_epoch: curTree.modelEpoch } : {}),
                values_revision: Math.max(0, Number(curStore.valuesRev ?? 0)),
                geometry_count: Array.isArray(curTree.geoms) ? curTree.geoms.length : 0,
              }
            : undefined
          const res = await agent3.turn(
            threadId,
            finalText,
            clientMessageId,
            attachmentIds,
            uiContext,
            threadEffort,
            browserContext,
          )
          if (
            uiContext &&
            useStore.getState().tree?.rev === preTreeRev &&
            useStore.getState().valuesRev === preValuesRev
          ) {
            await syncManualBaseline().catch(() => {})
          }
          if (sendTurnToken !== myToken || get().activeThreadId !== threadId) return true
          set({ attachments: [] })
          if (res.message) appendEvents([res.message])
          else set({ optimisticUserText: null })
          return true
        } catch (err) {
          if (sendTurnToken === myToken && get().activeThreadId === threadId) {
            set({
              runActive: false,
              optimisticUserText: null,
              lastError: toRuntimeError(err),
            })
          }
          return false
        }
      } finally {
        if (sendTurnToken === myToken) sendTurnInFlight = false
      }
    },

    stopRun: async (mode = 'stop') => {
      const threadId = get().activeThreadId
      if (!threadId || get().stopping) return
      set({ stopping: true })
      stream.scheduleStopReconcile(threadId)
      try {
        await agent3.stop(threadId, mode)
      } catch (err) {
        stream.clearStopReconcile()
        set({
          stopping: false,
          lastError: toRuntimeError(err),
        })
      }
    },

    resumeRun: async () => {
      const threadId = get().activeThreadId
      if (!threadId) return
      const { projectId } = useAgent.getState()
      stream.clearStopReconcile()
      set({ runActive: true, stopping: false, lastError: null })
      try {
        const preTreeRev = useStore.getState().tree?.rev
        const preValuesRev = useStore.getState().valuesRev
        const [uiContext] = await Promise.all([
          captureBrowserContext(projectId).catch(() => undefined),
          flushWorkspaceSync(projectId, 2000).catch(() => {}),
        ])
        await agent3.resume(threadId, uiContext)
        if (
          uiContext &&
          useStore.getState().tree?.rev === preTreeRev &&
          useStore.getState().valuesRev === preValuesRev
        ) {
          await syncManualBaseline().catch(() => {})
        }
      } catch (err) {
        set({
          runActive: false,
          lastError: toRuntimeError(err),
        })
      }
    },

    decideApproval: async (approvalId, approved, scope = 'once', reason) => {
      const threadId = get().activeThreadId
      const { projectId } = useAgent.getState()
      const target = get().pendingApprovals.find((a) => a.id === approvalId)
      set((s) => ({
        pendingApprovals: s.pendingApprovals.filter((a) => a.id !== approvalId),
        runActive: true,
        lastError: null,
      }))
      try {
        const preTreeRev = useStore.getState().tree?.rev
        const preValuesRev = useStore.getState().valuesRev
        const [uiContext] = await Promise.all([
          captureBrowserContext(projectId).catch(() => undefined),
          flushWorkspaceSync(projectId, 2000).catch(() => {}),
        ])
        // For approved decisions, commit the manual baseline BEFORE awaiting the 2s approval response
        // so SSE `tool_result` -> `enqueueCandidateLiveSync` arriving during that wait never sees a
        // stale `previewDiff` (and post-approval user edits made during the wait are never swallowed).
        if (
          approved &&
          uiContext?.manual_edit_diff &&
          useStore.getState().tree?.rev === preTreeRev &&
          useStore.getState().valuesRev === preValuesRev
        ) {
          await syncManualBaseline().catch(() => {})
        }
        await decideApprovalWithReason(
          approvalId,
          approved,
          scope,
          reason,
          uiContext as Record<string, unknown> | undefined,
          agent3.browserSessionId?.(),
        )
        if (
          !approved &&
          uiContext &&
          useStore.getState().tree?.rev === preTreeRev &&
          useStore.getState().valuesRev === preValuesRev
        ) {
          await syncManualBaseline().catch(() => {})
        }
      } catch (err) {
        if (get().activeThreadId !== threadId) return
        set((s) => ({
          pendingApprovals:
            target && !s.pendingApprovals.some((a) => a.id === approvalId)
              ? [...s.pendingApprovals, target]
              : s.pendingApprovals,
          runActive: false,
          lastError: toRuntimeError(err),
        }))
      }
    },

    answerQuestion: async (questionId, answer) => {
      const threadId = get().activeThreadId
      const { projectId } = useAgent.getState()
      const target = get().pendingQuestions.find((q) => q.question_id === questionId)
      set((s) => ({
        pendingQuestions: s.pendingQuestions.filter((q) => q.question_id !== questionId),
        optimisticAnswers: { ...s.optimisticAnswers, [questionId]: answer },
        runActive: true,
        lastError: null,
      }))
      try {
        const preTreeRev = useStore.getState().tree?.rev
        const preValuesRev = useStore.getState().valuesRev
        const [uiContext] = await Promise.all([
          captureBrowserContext(projectId).catch(() => undefined),
          flushWorkspaceSync(projectId, 2000).catch(() => {}),
        ])
        await agent3.answerQuestion(questionId, answer, uiContext)
        if (
          uiContext &&
          useStore.getState().tree?.rev === preTreeRev &&
          useStore.getState().valuesRev === preValuesRev
        ) {
          await syncManualBaseline().catch(() => {})
        }
      } catch (err) {
        if (get().activeThreadId !== threadId) return
        set((s) => {
          const nextOpt = { ...s.optimisticAnswers }
          delete nextOpt[questionId]
          return {
            pendingQuestions:
              target && !s.pendingQuestions.some((q) => q.question_id === questionId)
                ? [...s.pendingQuestions, target]
                : s.pendingQuestions,
            optimisticAnswers: nextOpt,
            runActive: false,
            lastError: toRuntimeError(err),
          }
        })
      }
    },

    attachFile: async (file) => {
      const threadId = get().activeThreadId
      if (!threadId) return
      try {
        const uploaded = await agent3.attach(threadId, file)
        if (get().activeThreadId !== threadId) return
        set((s) => ({ attachments: [...s.attachments, uploaded] }))
      } catch (err) {
        if (get().activeThreadId !== threadId) return
        set({ lastError: { message: err instanceof Error ? err.message : String(err), kind: classifyRuntimeErrorCode(err) } })
      }
    },

    removeAttachment: (id) =>
      set((s) => ({ attachments: s.attachments.filter((a) => a.attachment_id !== id) })),

    clearError: () => set({ lastError: null }),

    reconnectStream: () => {
      const threadId = get().activeThreadId
      if (threadId) stream.open(threadId, get().lastSeq, true)
    },

    disconnect: () => {
      stream.close()
      set({ sseConnected: false })
    },
  }
})

bindEffectThread(useAgentStore.getState)

useAgent.subscribe((state, prevState) => {
  if (state.connected && !prevState.connected) {
    void useAgentStore.getState().loadProviders()
  }
})
if (useAgent.getState().connected) {
  void useAgentStore.getState().loadProviders()
}
