/** Typed HTTP transport client for the Project-level 5-object Engineering Ledger. */
import { request } from '../httpClient'
import type { LedgerNodeCompare } from './ledgerTypes'
import type { ProjectLedger } from './ledgerPerfTypes'

export * from './ledgerTypes'
export * from './ledgerPerfTypes'

function postJson<T>(path: string, projectId: string, body: Record<string, unknown>): Promise<T> {
  return request<T>(`${path}?project_id=${encodeURIComponent(projectId)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export const ledgerClient = {
  get: (projectId: string) =>
    request<ProjectLedger>(`/api/agent3/ledger?project_id=${encodeURIComponent(projectId)}`),
  update: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/update', projectId, body),
  buildup: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/buildup', projectId, body),
  screen: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/screen', projectId, body),
  tradeoff: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/tradeoff', projectId, body),
  airfoil: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/airfoil', projectId, body),
  loadsWeight: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/loads-weight', projectId, body),
  dynamics: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/dynamics', projectId, body),
  performance: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/performance', projectId, body),
  sweep: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/sweep', projectId, body),
  bind: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/bind', projectId, body),
  importCsv: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/external-csv', projectId, body),
  rollback: (projectId: string, candidateRef: string, decisionNote?: string) =>
    postJson<ProjectLedger>('/api/agent3/ledger/rollback', projectId, {
      candidate_ref: candidateRef,
      ...(decisionNote ? { decision_note: decisionNote } : {}),
    }),
  compareNodes: (projectId: string, candidateA: string, candidateB: string) =>
    request<LedgerNodeCompare>(
      `/api/agent3/ledger/compare?project_id=${encodeURIComponent(projectId)}&candidate_a=${encodeURIComponent(candidateA)}&candidate_b=${encodeURIComponent(candidateB)}`,
    ),
  reviewPackageUrl: (projectId: string) =>
    `/api/agent3/projects/${encodeURIComponent(projectId)}/review-package`,
}
