import { describe, expect, it } from 'vitest'
import type { A3Event } from '../../agent/workbench/api3'
import { approvalCandidateInfo } from './approvalCandidate'

function candidateResult(candidateRef: string, label: string, applyMode: string, ok = true): A3Event {
  return {
    type: 'tool_result', thread_id: 'thread', run_id: 'run', seq: 1, created_at: '',
    payload: { tool: 'run_python', ok, data: { candidate_ref: candidateRef, label, apply_mode: applyMode } },
  }
}

describe('approval candidate context', () => {
  it('restores the matching human label and replacement mode after a thread reload', () => {
    const events = [
      candidateResult('older-candidate', 'concept_v1', 'patch_edit'),
      candidateResult('candidate-now', 'concept_v2', 'full_model'),
      candidateResult('candidate-now', 'wrong-later-result', 'patch_edit', false),
    ]

    expect(approvalCandidateInfo(events, 'candidate-now')).toEqual({ label: 'concept_v2', applyMode: 'full_model' })
  })

  it('never exposes an internal candidate reference as its display name', () => {
    expect(approvalCandidateInfo(
      [candidateResult('candidate-now', '0ac7d360e44546c58989295589d840fb', 'full_model')],
      'candidate-now',
    )).toEqual({ label: undefined, applyMode: 'full_model' })
  })

  it('returns no metadata for a different or missing candidate', () => {
    const events = [candidateResult('candidate-now', 'concept_v2', 'full_model')]
    expect(approvalCandidateInfo(events, 'other-candidate')).toBeNull()
    expect(approvalCandidateInfo(events, null)).toBeNull()
  })
})
