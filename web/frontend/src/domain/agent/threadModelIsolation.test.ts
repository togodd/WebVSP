import { beforeEach, describe, expect, it, vi } from 'vitest'

const { mockUsage, mockTrace, mockUpdateThread, mockProviders, mockThread, mockEngineeringTask, mockTurn } = vi.hoisted(() => ({
  mockUsage: vi.fn(),
  mockTrace: vi.fn(),
  mockUpdateThread: vi.fn(),
  mockProviders: vi.fn(),
  mockThread: vi.fn(),
  mockEngineeringTask: vi.fn(),
  mockTurn: vi.fn(),
}))

vi.mock('./agentStream', () => ({
  createAgentStreamController: () => ({
    open: vi.fn(),
    close: vi.fn(),
    clearStopReconcile: vi.fn(),
    scheduleStopReconcile: vi.fn(),
    reconnect: vi.fn(),
  }),
}))
vi.mock('../../agent/liveSync', () => ({
  cancelPendingLiveSync: vi.fn(),
  enqueueCandidateLiveSync: vi.fn(),
  flushWorkspaceSync: vi.fn(async () => {}),
  syncWorkspaceFileFromToolResult: vi.fn(),
}))
vi.mock('../../agent/candidateView', () => ({ useCandidateView: {} }))
vi.mock('../../agent/store', () => ({
  useAgent: {
    getState: () => ({ connected: false, projectId: 'proj-1' }),
    subscribe: () => () => {},
  },
}))
vi.mock('../../agent/workbench/api3', () => ({
  agent3: {
    usage: mockUsage,
    trace: mockTrace,
    updateThread: mockUpdateThread,
    providers: mockProviders,
    thread: mockThread,
    engineeringTask: mockEngineeringTask,
    turn: mockTurn,
  },
}))
vi.mock('../ledger/ledgerStore', () => ({ useLedgerStore: {} }))
vi.mock('../relay/relayStore', () => ({
  useRelayStore: {},
  syncManualBaseline: vi.fn(async () => {}),
}))
vi.mock('../../store', () => ({
  useStore: { getState: () => ({ tree: null, valuesRev: 0 }) },
}))
vi.mock('../../agent/workbench/browserContext', () => ({
  captureBrowserContext: vi.fn(async () => undefined),
}))
vi.mock('../../kernel/transport/candidateArtifacts', () => ({
  cancelPendingCandidatePreview: vi.fn(),
}))

import { AgentHttpError } from '../../agent/httpClient'
import { formatContextWindow, parseThreadReasoningEffort } from '../../agent/workbench/reasoning'
import { fetchHydratedTelemetry } from './agentSideEffects'
import { useAgentStore } from './agentStore'

describe('reasoning & context window helpers', () => {
  it('normalizes legacy reasoning values to thread-scoped efforts', () => {
    expect(parseThreadReasoningEffort('none')).toBe('off')
    expect(parseThreadReasoningEffort('high')).toBe('medium')
    expect(parseThreadReasoningEffort('xhigh')).toBe('medium')
    expect(parseThreadReasoningEffort('low')).toBe('low')
    expect(parseThreadReasoningEffort('unknown')).toBe('default')
    expect(parseThreadReasoningEffort(undefined)).toBe('default')
  })

  it('formats standard and custom context windows compactly', () => {
    expect(formatContextWindow(32_768)).toBe('32K')
    expect(formatContextWindow(131_072)).toBe('128K')
    expect(formatContextWindow(1_048_576)).toBe('1M')
    expect(formatContextWindow(100_000)).toBe('100K')
  })
})

describe('thread-scoped telemetry hydration', () => {
  beforeEach(() => {
    mockUsage.mockReset()
    mockTrace.mockReset()
  })

  it('passes threadId to agent3.usage and isolates thread last_prompt_tokens from project totals', async () => {
    mockTrace.mockResolvedValueOnce({
      summary: { prompt_tokens: 90_000, completion_tokens: 12_000, cached_tokens: 0, step_count: 5 },
    })
    mockUsage.mockResolvedValueOnce({
      input_tokens: 90_000,
      output_tokens: 12_000,
      last_prompt_tokens: 4_200,
      context_budget: 32_768,
    })

    const tel = await fetchHydratedTelemetry('th-b', 'proj-1', [], 131_072)
    expect(mockUsage).toHaveBeenCalledWith('proj-1', 'th-b')
    expect(tel.lastPromptTokens).toBe(4_200)
    expect(tel.contextBudget).toBe(32_768)
    expect(tel.promptTokens).toBe(90_000)
  })

  it('keeps lastPromptTokens at 0 on a fresh thread instead of falling back to cumulative totals', async () => {
    mockTrace.mockResolvedValueOnce({
      summary: { prompt_tokens: 0, completion_tokens: 0, cached_tokens: 0, step_count: 0 },
    })
    mockUsage.mockResolvedValueOnce({
      input_tokens: 90_000,
      output_tokens: 12_000,
      last_prompt_tokens: 0,
      context_budget: 65_536,
    })

    const tel = await fetchHydratedTelemetry('th-empty', 'proj-1', [], 131_072)
    expect(tel.lastPromptTokens).toBe(0)
    expect(tel.contextBudget).toBe(65_536)
  })
})

describe('agentStore thread model & reasoning isolation', () => {
  beforeEach(() => {
    mockUpdateThread.mockReset()
    mockProviders.mockReset()
    mockThread.mockReset()
    useAgentStore.setState({
      activeThreadId: 'th-1',
      runActive: false,
      stopping: false,
      modelSwitching: false,
      lastError: null,
      composerDrafts: { 'th-1': 'keep my unsent draft' },
      threads: [
        {
          id: 'th-1',
          project_id: 'proj-1',
          title: 'Thread 1',
          status: 'idle',
          last_seq: 0,
          provider_id: 'gw-a',
          model_id: 'model-a',
          resolved_provider_id: 'gw-a',
          resolved_model_id: 'model-a',
          reasoning_effort: 'default',
          context_budget: 131_072,
          supported_reasoning_efforts: ['default', 'off', 'low', 'medium'],
        },
      ],
      telemetry: {
        promptTokens: 50_000,
        completionTokens: 4_000,
        cachedTokens: 0,
        reasoningTokens: 0,
        lastPromptTokens: 18_000,
        contextBudget: 131_072,
        stepCount: 3,
        model: 'model-a',
        steps: [],
      },
    })
  })

  it('locks modelSwitching during PATCH, updates budget, and resets stale lastPromptTokens on model change', async () => {
    let seenLock = false
    mockUpdateThread.mockImplementationOnce(async () => {
      seenLock = useAgentStore.getState().modelSwitching
      return {
        id: 'th-1',
        project_id: 'proj-1',
        title: 'Thread 1',
        status: 'idle',
        last_seq: 0,
        provider_id: 'gw-b',
        model_id: 'model-b',
        resolved_provider_id: 'gw-b',
        resolved_model_id: 'model-b',
        reasoning_effort: 'default',
        context_budget: 32_768,
        supported_reasoning_efforts: [],
      }
    })

    const ok = await useAgentStore.getState().updateThreadModel('gw-b', 'model-b')
    expect(ok).toBe(true)
    expect(seenLock).toBe(true)
    expect(useAgentStore.getState().modelSwitching).toBe(false)
    expect(useAgentStore.getState().telemetry.contextBudget).toBe(32_768)
    expect(useAgentStore.getState().telemetry.lastPromptTokens).toBe(0)
    expect(useAgentStore.getState().threads[0]?.model_id).toBe('model-b')
  })

  it('rolls back model & telemetry on PATCH failure while preserving composerDrafts and surfacing error code', async () => {
    mockUpdateThread.mockRejectedValueOnce(
      new AgentHttpError(409, { code: 'THREAD_RUNNING', message: 'Cannot switch while running' }, 'Conflict'),
    )

    const ok = await useAgentStore.getState().updateThreadModel('gw-b', 'model-b')
    expect(ok).toBe(false)
    const st = useAgentStore.getState()
    expect(st.modelSwitching).toBe(false)
    expect(st.threads[0]?.model_id).toBe('model-a')
    expect(st.telemetry.lastPromptTokens).toBe(18_000)
    expect(st.composerDrafts['th-1']).toBe('keep my unsent draft')
    expect(st.lastError?.code).toBe('THREAD_RUNNING')
  })

  it('resets lastPromptTokens when switching to a same-named model on a different gateway', async () => {
    mockUpdateThread.mockResolvedValueOnce({
      id: 'th-1',
      project_id: 'proj-1',
      title: 'Thread 1',
      status: 'idle',
      last_seq: 0,
      provider_id: 'gw-b',
      model_id: 'model-a',
      resolved_provider_id: 'gw-b',
      resolved_model_id: 'model-a',
      reasoning_effort: 'default',
      context_budget: 16_384,
      supported_reasoning_efforts: [],
    })

    const ok = await useAgentStore.getState().updateThreadModel('gw-b', 'model-a')
    expect(ok).toBe(true)
    expect(useAgentStore.getState().telemetry.lastPromptTokens).toBe(0)
    expect(useAgentStore.getState().telemetry.contextBudget).toBe(16_384)
    expect(useAgentStore.getState().threads[0]?.provider_id).toBe('gw-b')
  })

  it('rolls back reasoning effort on PATCH failure and preserves draft', async () => {
    mockUpdateThread.mockRejectedValueOnce(
      new AgentHttpError(409, { code: 'THREAD_RUNNING', message: 'Busy' }, 'Conflict'),
    )

    const ok = await useAgentStore.getState().updateThreadReasoning('low')
    expect(ok).toBe(false)
    const st = useAgentStore.getState()
    expect(st.threads[0]?.reasoning_effort).toBe('default')
    expect(st.composerDrafts['th-1']).toBe('keep my unsent draft')
    expect(st.lastError?.code).toBe('THREAD_RUNNING')
  })

  it('P1-5: an earlier loadProviders thread GET never overwrites a newer successful model PATCH', async () => {
    let resolveStaleGet!: (value: { thread: Record<string, unknown>; events: [] }) => void
    const staleGetPromise = new Promise<{ thread: Record<string, unknown>; events: [] }>((resolve) => {
      resolveStaleGet = resolve
    })
    mockProviders.mockResolvedValueOnce([])
    mockThread.mockReturnValueOnce(staleGetPromise)
    mockUpdateThread.mockResolvedValueOnce({
      id: 'th-1',
      project_id: 'proj-1',
      title: 'Thread 1',
      status: 'idle',
      last_seq: 0,
      provider_id: 'gw-b',
      model_id: 'beta',
      resolved_provider_id: 'gw-b',
      resolved_model_id: 'beta',
      reasoning_effort: 'default',
      context_budget: 32_768,
      supported_reasoning_efforts: [],
    })

    // 1) Opening the model menu triggers loadProviders(), which fires background GET /threads/th-1.
    await useAgentStore.getState().loadProviders()
    expect(mockThread).toHaveBeenCalledWith('th-1')

    // 2) User immediately picks gw-b / beta (32K) before the earlier GET returns.
    const ok = await useAgentStore.getState().updateThreadModel('gw-b', 'beta')
    expect(ok).toBe(true)
    expect(useAgentStore.getState().threads[0]?.model_id).toBe('beta')
    expect(useAgentStore.getState().telemetry.contextBudget).toBe(32_768)

    // 3) Stale GET resolves with old gw-a / model-a (128K) -> MUST be discarded!
    resolveStaleGet({
      thread: {
        id: 'th-1',
        project_id: 'proj-1',
        title: 'Thread 1',
        status: 'idle',
        last_seq: 0,
        provider_id: 'gw-a',
        model_id: 'model-a',
        resolved_provider_id: 'gw-a',
        resolved_model_id: 'model-a',
        reasoning_effort: 'default',
        context_budget: 131_072,
        supported_reasoning_efforts: ['default', 'off', 'low', 'medium'],
      },
      events: [],
    })
    await Promise.resolve()
    await Promise.resolve()

    const st = useAgentStore.getState()
    expect(st.threads[0]?.provider_id).toBe('gw-b')
    expect(st.threads[0]?.model_id).toBe('beta')
    expect(st.threads[0]?.context_budget).toBe(32_768)
    expect(st.telemetry.contextBudget).toBe(32_768)
    expect(st.telemetry.model).toBe('beta')
  })

  it('P1-5: an earlier loadProviders thread GET never reverts a newer reasoning_effort PATCH', async () => {
    let resolveStaleGet!: (value: { thread: Record<string, unknown>; events: [] }) => void
    const staleGetPromise = new Promise<{ thread: Record<string, unknown>; events: [] }>((resolve) => {
      resolveStaleGet = resolve
    })
    mockProviders.mockResolvedValueOnce([])
    mockThread.mockReturnValueOnce(staleGetPromise)
    mockUpdateThread.mockResolvedValueOnce({
      ...useAgentStore.getState().threads[0],
      reasoning_effort: 'low',
    })

    await useAgentStore.getState().loadProviders()
    const ok = await useAgentStore.getState().updateThreadReasoning('low')
    expect(ok).toBe(true)
    expect(useAgentStore.getState().threads[0]?.reasoning_effort).toBe('low')

    resolveStaleGet({
      thread: { ...useAgentStore.getState().threads[0], reasoning_effort: 'default' },
      events: [],
    })
    await Promise.resolve()
    await Promise.resolve()

    expect(useAgentStore.getState().threads[0]?.reasoning_effort).toBe('low')
  })

  it('P1-2: loadProviders started before PATCH and resolving mid-PATCH never reverts committed model', async () => {
    let resolveProviders!: (list: unknown[]) => void
    mockProviders.mockReturnValueOnce(new Promise((resolve) => { resolveProviders = resolve }))
    let resolvePatch!: (thread: Record<string, unknown>) => void
    mockUpdateThread.mockReturnValueOnce(new Promise((resolve) => { resolvePatch = resolve }))
    let resolveStaleDetail!: (val: { thread: Record<string, unknown>; events: [] }) => void
    mockThread.mockReturnValueOnce(new Promise((resolve) => { resolveStaleDetail = resolve }))

    // 1) Open menu -> loadProviders() starts while thread is still model-a (128K).
    const provPromise = useAgentStore.getState().loadProviders()
    // 2) User immediately picks model-b from cached list -> PATCH is in flight.
    const patchPromise = useAgentStore.getState().updateThreadModel('gw-b', 'beta')
    // 3) providers() resolves while PATCH is still pending.
    resolveProviders([])
    await provPromise
    // 4) PATCH commits gw-b / beta (32K).
    resolvePatch({
      id: 'th-1',
      project_id: 'proj-1',
      title: 'Thread 1',
      status: 'idle',
      last_seq: 0,
      provider_id: 'gw-b',
      model_id: 'beta',
      resolved_provider_id: 'gw-b',
      resolved_model_id: 'beta',
      reasoning_effort: 'default',
      context_budget: 32_768,
      supported_reasoning_efforts: [],
    })
    expect(await patchPromise).toBe(true)

    // Even if a thread detail GET had been triggered, resolving with stale model-a must never overwrite beta.
    resolveStaleDetail?.({
      thread: {
        id: 'th-1',
        project_id: 'proj-1',
        title: 'Thread 1',
        status: 'idle',
        last_seq: 0,
        provider_id: 'gw-a',
        model_id: 'model-a',
        resolved_provider_id: 'gw-a',
        resolved_model_id: 'model-a',
        reasoning_effort: 'default',
        context_budget: 131_072,
        supported_reasoning_efforts: [],
      },
      events: [],
    })
    await Promise.resolve()
    await Promise.resolve()

    const st = useAgentStore.getState()
    expect(st.threads[0]?.provider_id).toBe('gw-b')
    expect(st.threads[0]?.model_id).toBe('beta')
    expect(st.threads[0]?.context_budget).toBe(32_768)
    expect(st.telemetry.model).toBe('beta')
    expect(st.telemetry.contextBudget).toBe(32_768)
  })

  it('P1-2: stale thread refresh from an earlier loadProviders never overwrites a newer refresh', async () => {
    let resolveFirstGet!: (val: { thread: Record<string, unknown>; events: [] }) => void
    let resolveSecondGet!: (val: { thread: Record<string, unknown>; events: [] }) => void
    mockProviders.mockResolvedValueOnce([]).mockResolvedValueOnce([])
    mockThread
      .mockReturnValueOnce(new Promise((resolve) => { resolveFirstGet = resolve }))
      .mockReturnValueOnce(new Promise((resolve) => { resolveSecondGet = resolve }))

    await useAgentStore.getState().loadProviders()
    await useAgentStore.getState().loadProviders()

    // Newer refresh returns first with updated 16K context budget.
    resolveSecondGet({
      thread: {
        ...useAgentStore.getState().threads[0],
        context_budget: 16_384,
      },
      events: [],
    })
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(useAgentStore.getState().threads[0]?.context_budget).toBe(16_384)
    expect(useAgentStore.getState().telemetry.contextBudget).toBe(16_384)

    // Older refresh arrives late with stale 128K budget -> MUST be discarded!
    resolveFirstGet({
      thread: {
        ...useAgentStore.getState().threads[0],
        context_budget: 131_072,
      },
      events: [],
    })
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(useAgentStore.getState().threads[0]?.context_budget).toBe(16_384)
    expect(useAgentStore.getState().telemetry.contextBudget).toBe(16_384)
  })

  it('P2-3: late /usage from selectThread never restores previous model prompt tokens after switching', async () => {
    const threadA = {
      id: 'th-4',
      project_id: 'proj-1',
      title: 'Thread 4',
      status: 'idle' as const,
      last_seq: 0,
      provider_id: 'gw-a',
      model_id: 'alpha',
      resolved_provider_id: 'gw-a',
      resolved_model_id: 'alpha',
      reasoning_effort: 'default' as const,
      context_budget: 131_072,
      supported_reasoning_efforts: [],
    }
    const threadB = {
      ...threadA,
      provider_id: 'gw-b',
      model_id: 'beta',
      resolved_provider_id: 'gw-b',
      resolved_model_id: 'beta',
      context_budget: 16_384,
    }
    useAgentStore.setState({
      activeThreadId: null,
      threads: [threadA],
      runActive: false,
      stopping: false,
      modelSwitching: false,
      lastError: null,
    })
    mockEngineeringTask.mockResolvedValueOnce({ task: null })
    mockTrace.mockResolvedValueOnce(null)
    mockThread.mockResolvedValueOnce({ thread: threadA, events: [] })
    let releaseUsage!: (u: { last_prompt_tokens: number; context_budget: number }) => void
    mockUsage.mockReturnValueOnce(new Promise((resolve) => { releaseUsage = resolve }))
    mockUpdateThread.mockResolvedValueOnce(threadB)

    const hydration = useAgentStore.getState().selectThread('th-4')
    expect(useAgentStore.getState().loadingThread).toBe(true)

    const ok = await useAgentStore.getState().updateThreadModel('gw-b', 'beta')
    expect(ok).toBe(true)
    expect(useAgentStore.getState().telemetry.lastPromptTokens).toBe(0)
    expect(useAgentStore.getState().telemetry.contextBudget).toBe(16_384)

    // Slow /usage for previous model alpha arrives with 24,000 tokens -> MUST NOT pollute beta's 16K bar!
    releaseUsage({ last_prompt_tokens: 24_000, context_budget: 131_072 })
    await hydration

    const st = useAgentStore.getState()
    expect(st.threads[0]?.model_id).toBe('beta')
    expect(st.telemetry.model).toBe('beta')
    expect(st.telemetry.contextBudget).toBe(16_384)
    expect(st.telemetry.lastPromptTokens).toBe(0)
    expect(st.lastError).toBeNull()
  })

  it('P1-2 (round 3): pinned target thread/project prevents async apply from mutating a different thread', async () => {
    const threadA = {
      ...useAgentStore.getState().threads[0],
      id: 'th-a',
      model_id: 'alpha',
      resolved_model_id: 'alpha',
    }
    const threadB = {
      ...useAgentStore.getState().threads[0],
      id: 'th-b',
      model_id: 'alpha',
      resolved_model_id: 'alpha',
    }
    useAgentStore.setState({
      activeThreadId: 'th-b',
      threads: [threadA, threadB],
      runActive: false,
      stopping: false,
      modelSwitching: false,
    })

    // Caller initiated apply on th-a, then user switched to th-b before apply executed.
    const okWrongThread = await useAgentStore.getState().updateThreadModel('gw-b', 'beta', {
      expectedThreadId: 'th-a',
      expectedProjectId: 'proj-1',
    })
    expect(okWrongThread).toBe(false)
    expect(mockUpdateThread).not.toHaveBeenCalled()
    expect(useAgentStore.getState().threads.find((t) => t.id === 'th-b')?.model_id).toBe('alpha')

    // Caller initiated apply under a different projectId -> also rejected without issuing PATCH.
    const okWrongProj = await useAgentStore.getState().updateThreadModel('gw-b', 'beta', {
      expectedThreadId: 'th-b',
      expectedProjectId: 'proj-other',
    })
    expect(okWrongProj).toBe(false)
    expect(mockUpdateThread).not.toHaveBeenCalled()
  })

  it('P2-4: loadProviders refreshes thread usage together with budget so gateway URL change resets 24K -> 0', async () => {
    mockProviders.mockResolvedValueOnce([])
    mockThread.mockResolvedValueOnce({
      thread: {
        ...useAgentStore.getState().threads[0],
        context_budget: 16_384,
      },
      events: [],
    })
    mockUsage.mockResolvedValueOnce({
      input_tokens: 24_000,
      output_tokens: 100,
      last_prompt_tokens: 0,
      context_budget: 16_384,
    })

    await useAgentStore.getState().loadProviders()
    await Promise.resolve()
    await Promise.resolve()

    const st = useAgentStore.getState()
    expect(st.threads[0]?.context_budget).toBe(16_384)
    expect(st.telemetry.contextBudget).toBe(16_384)
    expect(st.telemetry.lastPromptTokens).toBe(0)
  })

  it('P2-4: stale selectThread returning 128K/24K after loadProviders committed 16K/0 must not revert it', async () => {
    const oldThread = {
      ...useAgentStore.getState().threads[0],
      id: 'th-sync',
      context_budget: 131_072,
    }
    const freshThread = {
      ...oldThread,
      context_budget: 16_384,
    }
    useAgentStore.setState({ activeThreadId: null, threads: [oldThread] })

    let releaseSelectThread!: (val: { thread: typeof oldThread; events: [] }) => void
    mockThread
      .mockReturnValueOnce(new Promise((resolve) => { releaseSelectThread = resolve }))
      .mockResolvedValueOnce({ thread: freshThread, events: [] })
    mockEngineeringTask.mockResolvedValueOnce({ task: null })
    mockTrace.mockResolvedValueOnce(null)
    mockUsage
      .mockResolvedValueOnce({ last_prompt_tokens: 24_000, context_budget: 131_072 })
      .mockResolvedValueOnce({ last_prompt_tokens: 0, context_budget: 16_384 })
    mockProviders.mockResolvedValueOnce([])

    const selPromise = useAgentStore.getState().selectThread('th-sync')
    await useAgentStore.getState().loadProviders()
    await Promise.resolve()
    await Promise.resolve()
    expect(useAgentStore.getState().threads[0]?.context_budget).toBe(16_384)
    expect(useAgentStore.getState().telemetry.lastPromptTokens).toBe(0)

    // Slow selectThread resolves with old 128K + 24,000 -> MUST keep 16K + 0!
    releaseSelectThread({ thread: oldThread, events: [] })
    await selPromise

    const st = useAgentStore.getState()
    expect(st.threads[0]?.context_budget).toBe(16_384)
    expect(st.telemetry.contextBudget).toBe(16_384)
    expect(st.telemetry.lastPromptTokens).toBe(0)
  })

  it('P2-4: pure reasoning_effort change mid-selectThread keeps both new effort and hydrated prompt tokens', async () => {
    const baseThread = {
      ...useAgentStore.getState().threads[0],
      id: 'th-effort',
      reasoning_effort: 'default' as const,
      context_budget: 131_072,
    }
    useAgentStore.setState({ activeThreadId: null, threads: [baseThread] })

    let releaseUsage!: (val: { last_prompt_tokens: number; context_budget: number }) => void
    mockThread.mockResolvedValueOnce({ thread: baseThread, events: [] })
    mockEngineeringTask.mockResolvedValueOnce({ task: null })
    mockTrace.mockResolvedValueOnce(null)
    mockUsage.mockReturnValueOnce(new Promise((resolve) => { releaseUsage = resolve }))
    mockUpdateThread.mockResolvedValueOnce({ ...baseThread, reasoning_effort: 'low' })

    const selPromise = useAgentStore.getState().selectThread('th-effort')
    expect(await useAgentStore.getState().updateThreadReasoning('low')).toBe(true)

    releaseUsage({ last_prompt_tokens: 14_500, context_budget: 131_072 })
    await selPromise

    const st = useAgentStore.getState()
    expect(st.threads[0]?.reasoning_effort).toBe('low')
    expect(st.telemetry.lastPromptTokens).toBe(14_500)
  })

  it('P2-5: sending a turn after switching models never resurrects previous model name or prompt tokens', async () => {
    const prevStep = {
      seq: 2,
      thread_id: 'th-1',
      run_id: 'run-old',
      type: 'model_step' as const,
      created_at: '2026-12-17T00:00:00Z',
      payload: {
        step: 1,
        title: 'qwen3',
        model: 'qwen3',
        status: 'ok',
        prompt_tokens: 24_000,
        completion_tokens: 500,
        cached_tokens: 0,
        reasoning_tokens: 0,
        duration_ms: 120,
      },
    }
    useAgentStore.setState({
      events: [prevStep],
      lastSeq: 2,
      telemetry: {
        model: 'qwen3',
        promptTokens: 24_000,
        completionTokens: 500,
        cachedTokens: 0,
        reasoningTokens: 0,
        lastPromptTokens: 24_000,
        contextBudget: 131_072,
        stepCount: 1,
        steps: [],
      },
    })

    // 1) Switch thread model from qwen3 (128K, 24K used) to beta (16K, 0 used).
    mockUpdateThread.mockResolvedValueOnce({
      ...useAgentStore.getState().threads[0],
      provider_id: 'gw-b',
      model_id: 'beta',
      resolved_provider_id: 'gw-b',
      resolved_model_id: 'beta',
      context_budget: 16_384,
    })
    expect(await useAgentStore.getState().updateThreadModel('gw-b', 'beta')).toBe(true)
    expect(useAgentStore.getState().telemetry.model).toBe('beta')
    expect(useAgentStore.getState().telemetry.lastPromptTokens).toBe(0)

    // 2) Send next user message -> backend returns user_message event (no new model_step yet).
    mockTurn.mockResolvedValueOnce({
      run: { id: 'run-new', thread_id: 'th-1', status: 'queued', step: 0 },
      message: {
        seq: 3,
        thread_id: 'th-1',
        run_id: 'run-new',
        type: 'user_message',
        created_at: '2026-12-17T00:01:00Z',
        payload: { text: 'hello beta' },
      },
    })
    expect(await useAgentStore.getState().sendTurn('hello beta')).toBe(true)

    // Active telemetry MUST remain beta / 0 / 16K — NEVER revert to qwen3 / 24,000!
    const st = useAgentStore.getState()
    expect(st.telemetry.model).toBe('beta')
    expect(st.telemetry.lastPromptTokens).toBe(0)
    expect(st.telemetry.contextBudget).toBe(16_384)
    expect(st.telemetry.promptTokens).toBe(24_000)
  })
})
