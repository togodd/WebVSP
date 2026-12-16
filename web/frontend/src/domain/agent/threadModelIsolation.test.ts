import { beforeEach, describe, expect, it, vi } from 'vitest'

const { mockUsage, mockTrace, mockUpdateThread, mockProviders, mockThread } = vi.hoisted(() => ({
  mockUsage: vi.fn(),
  mockTrace: vi.fn(),
  mockUpdateThread: vi.fn(),
  mockProviders: vi.fn(),
  mockThread: vi.fn(),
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
})
