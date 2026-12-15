import { useAgentStore } from '../domain/agent/agentStore'
import { request } from './httpClient'
import { useAgent } from './store'

type Operation = 'apply_live' | 'open_model' | 'save_candidate' | 'overwrite'
export function effectGuard(projectId = useAgent.getState().projectId, threadId = useAgentStore.getState().activeThreadId) {
  return async (action: Operation, runId?: string, candidate?: { eventSeq: number; candidateRef: string; sha: string }) => {
    const current = () => {
      const s = useAgent.getState()
      return projectId === s.projectId && threadId === useAgentStore.getState().activeThreadId && (!runId || !useAgentStore.getState().stopping)
    }
    if (!projectId || !threadId || !current()) throw new Error('No current project and thread for this operation.')
    const query = new URLSearchParams({ project_id: projectId, action, run_id: runId ?? '', automatic: String(Boolean(candidate)) })
    if (candidate) {
      query.set('event_seq', String(candidate.eventSeq))
      query.set('candidate_ref', candidate.candidateRef)
      query.set('snapshot_sha256', candidate.sha)
    }
    const decision = await request<{ allowed: boolean }>(`/api/agent3/threads/${threadId}/effect?${query}`, { cache: 'no-store' })
    if (!current() || !decision.allowed) throw new Error('This operation is outside the current task permissions.')
  }
}
