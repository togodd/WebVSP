import { request } from './httpClient'
import { useAgent } from './store'

export type BrowserEffectAction = 'apply_live' | 'open_model' | 'save_candidate' | 'overwrite'

export class EffectGuardError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'EffectGuardError'
  }
}

type ThreadState = { activeThreadId: string | null; stopping: boolean }
let readThread: () => ThreadState = () => ({ activeThreadId: null, stopping: false })

export function bindEffectThread(reader: () => ThreadState) {
  readThread = reader
}

export function currentEffectThread() {
  return readThread().activeThreadId
}

export function effectGuard(projectId = useAgent.getState().projectId, threadId = currentEffectThread()) {
  return async (
    action: BrowserEffectAction,
    runId?: string,
    candidate?: { eventSeq: number; candidateRef: string; sha: string },
  ) => {
    const current = () => {
      const thread = readThread()
      return projectId === useAgent.getState().projectId && threadId === thread.activeThreadId && (!runId || !thread.stopping)
    }
    if (!projectId || !threadId || !current()) {
      throw new EffectGuardError('No current project and thread for this operation.')
    }
    const query = new URLSearchParams({
      project_id: projectId,
      action,
      run_id: runId ?? '',
      automatic: String(Boolean(candidate)),
    })
    if (candidate) {
      query.set('event_seq', String(candidate.eventSeq))
      query.set('candidate_ref', candidate.candidateRef)
      query.set('snapshot_sha256', candidate.sha)
    }
    const decision = await request<{ allowed: boolean }>(`/api/agent3/threads/${threadId}/effect?${query}`, { cache: 'no-store' })
    if (!current() || !decision.allowed) {
      throw new EffectGuardError('This operation is outside the current task permissions.')
    }
  }
}
