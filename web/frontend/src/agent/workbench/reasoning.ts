import { readStorage, writeStorage } from '../../lib/storage'

export const REASONING_EFFORTS = ['none', 'low', 'medium'] as const
export type ReasoningEffort = typeof REASONING_EFFORTS[number]
const KEY = 'webvsp.agent.reasoning-effort'

export function parseReasoningEffort(value: unknown): ReasoningEffort | null {
  return value === 'none' || value === 'low' || value === 'medium' ? value : null
}

export function readStoredReasoningEffort(storage?: Pick<Storage, 'getItem'>): ReasoningEffort | null {
  try {
    return parseReasoningEffort(storage ? storage.getItem(KEY) : readStorage(KEY))
  } catch {
    return null
  }
}

export function writeReasoningEffort(effort: ReasoningEffort): void {
  writeStorage(KEY, effort)
}
