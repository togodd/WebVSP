import { describe, expect, it, vi } from 'vitest'

import { bufferStreamingDraft, type StreamingDraft } from '../../agent/workbench/streaming'
import { buildDraftCapturePatch } from './agentSideEffects'

vi.mock('../../agent/liveSync', () => ({ enqueueCandidateLiveSync: vi.fn(), syncWorkspaceFileFromToolResult: vi.fn() }))
vi.mock('../../agent/candidateView', () => ({ useCandidateView: {} }))
vi.mock('../../agent/store', () => ({ useAgent: {} }))
vi.mock('../../agent/workbench/api3', () => ({ agent3: {} }))
vi.mock('../ledger/ledgerStore', () => ({ useLedgerStore: {} }))
vi.mock('../relay/relayStore', () => ({ useRelayStore: {} }))

const draft = {
  runId: 'run',
  text: 'Interrupted text',
  reasoning: 'Interrupted reasoning',
  startedAt: 1,
  reasoningStartedAt: 1,
}
const state = { lastSeq: 4, optimisticUserText: null, reasoningSnapshots: [], partialStopTexts: [] }

describe('provider retry drafts', () => {
  it('discards interrupted generation without retaining partial output', () => {
    expect(buildDraftCapturePatch(draft, { kind: 'stream_reset', reason: 'provider_retry' }, state)).toBeNull()
  })

  it('retains the existing partial-output behavior when the user stops', () => {
    const patch = buildDraftCapturePatch(draft, { kind: 'stream_reset', reason: 'cancelled' }, state)
    expect(patch?.partialStopTexts?.[0].text).toBe(draft.text)
    expect(patch?.reasoningSnapshots?.[0].text).toBe(draft.reasoning)
  })

  it('does not duplicate streamed reasoning when superseded by a durable reasoning event', () => {
    const captured: { reasoningSnapshots: unknown[]; partialStopTexts: unknown[] } = {
      reasoningSnapshots: [],
      partialStopTexts: [],
    }
    const rendered: Array<StreamingDraft | null> = []
    const buf = bufferStreamingDraft(
      'th_1',
      (d) => rendered.push(d),
      { request: (fn) => { fn(0); return 1 }, cancel: () => {} },
      (d, trigger) => {
        const patch = buildDraftCapturePatch(d, trigger, {
          lastSeq: 4,
          optimisticUserText: null,
          reasoningSnapshots: [],
          partialStopTexts: [],
        })
        if (patch?.reasoningSnapshots) captured.reasoningSnapshots.push(...patch.reasoningSnapshots)
        if (patch?.partialStopTexts) captured.partialStopTexts.push(...patch.partialStopTexts)
      },
    )
    buf.onEphemeral('reasoning_delta', { thread_id: 'th_1', run_id: 'run_1', text: 'Check static margin first.' })
    buf.onDurable({
      thread_id: 'th_1',
      seq: 5,
      type: 'reasoning',
      payload: { text: 'Check static margin first.' },
      run_id: 'run_1',
      created_at: '2026-12-17T00:00:00Z',
    })
    buf.onDurable({
      thread_id: 'th_1',
      seq: 6,
      type: 'tool_call',
      payload: { call_id: 'c1', name: 'inspect_live', arguments: {} },
      run_id: 'run_1',
      created_at: '2026-12-17T00:00:01Z',
    })
    expect(captured.reasoningSnapshots).toHaveLength(0)
    expect(rendered.at(-1)).toBeNull()
  })
})
