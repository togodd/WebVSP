import { describe, expect, it, vi } from 'vitest'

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
})
