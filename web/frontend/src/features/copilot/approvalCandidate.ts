import type { ApplyMode } from '../../agent/candidateApply'
import type { A3Event } from '../../agent/workbench/api3'
import { asRecord } from '../../lib/records'

export interface ApprovalCandidateInfo {
  label?: string
  applyMode?: ApplyMode
}

const INTERNAL_REFERENCE_RE = /^(?:[0-9a-f]{32}|[0-9a-f-]{36})$/i

export function approvalCandidateInfo(
  events: readonly A3Event[],
  candidateRef: string | null,
): ApprovalCandidateInfo | null {
  if (!candidateRef) return null

  for (let index = events.length - 1; index >= 0; index -= 1) {
    const event = events[index]
    if (event.type !== 'tool_result' || event.payload.tool !== 'run_python' || event.payload.ok !== true) continue
    const data = asRecord(event.payload.data)
    if (data.candidate_ref !== candidateRef) continue

    const rawLabel = typeof data.label === 'string' ? data.label.trim() : ''
    const label = rawLabel && !INTERNAL_REFERENCE_RE.test(rawLabel) ? rawLabel : undefined
    const applyMode = data.apply_mode === 'full_model' || data.apply_mode === 'patch_edit'
      ? data.apply_mode
      : undefined
    if (label || applyMode) return { label, applyMode }
  }

  return null
}
