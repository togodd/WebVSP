import { expect, it } from 'vitest'
import { deriveFromEvents } from '../agent/eventDerivation'
import { selectStudioState, type StudioProjectionInput } from './selectStudioState'

const task = {
  id: 'task', thread_id: 'thread', status: 'waiting_browser', objective: 'Recheck mass',
  stages: [], budget: { analysis_limit: 10, analysis_used: 2 }, updated_at: '',
}
const ready: StudioProjectionInput = {
  locale: 'zh', agentConnected: true, bridgeConnected: true, engineConnected: true,
  tree: null, ledger: null, candidateLabel: null, candidateDigest: null, candidateSnapshot: null,
  candidateOpened: false, candidateHasMeshes: false, undo: null, previewDiff: null, pinned: {},
  runActive: false, stopping: false, task, activeTool: null, pendingApprovals: [], pendingQuestions: [],
  lastError: { kind: 'HOST_OFFLINE', message: 'Open the project in a connected tab' },
}

it('offers resume on a reconnected browser without replaying the previous tab’s error', () => {
  for (const disconnected of [{ engineConnected: false }, { bridgeConnected: false }, { agentConnected: false }]) {
    expect(selectStudioState({ ...ready, ...disconnected }).phase).toBe('offline')
  }
  expect(selectStudioState(ready).actionPill.primaryAction).toBe('resume')
  expect(selectStudioState({ ...ready, lastError: null }).phase).toBe('paused')
  expect(selectStudioState({ ...ready, lastError: { kind: 'OUTCOME_UNKNOWN', message: 'check' } }).phase).toBe('error_unknown')
  expect(selectStudioState({ ...ready, task: null }).phase).toBe('offline')
})

it('preserves waiting_browser when deriving the suspended task from the live stream', () => {
  const base = { thread_id: 'thread', run_id: 'run', created_at: '' }
  const state = deriveFromEvents([
    { ...base, seq: 1, type: 'task_progress', payload: { task } },
    { ...base, seq: 2, type: 'task_suspended', payload: { status: 'waiting_browser' } },
    { ...base, seq: 3, type: 'run_state', payload: { status: 'waiting_browser' } },
  ], {}, {})
  expect(state.task?.status).toBe('waiting_browser')
  expect(state.runActive).toBe(false)
})
