import { create } from 'zustand'

export const REASONING_EFFORTS = ['none', 'low', 'medium'] as const
export type ReasoningEffort = typeof REASONING_EFFORTS[number]
const KEY = 'webvsp.agent.reasoning-effort'

export function readReasoningEffort(storage: Pick<Storage, 'getItem'> = localStorage): ReasoningEffort {
  try {
    const saved = storage.getItem(KEY)
    return saved === 'low' || saved === 'medium' ? saved : 'none'
  } catch {
    return 'none'
  }
}

export const useReasoning = create<{
  effort: ReasoningEffort
  setEffort: (effort: ReasoningEffort) => void
}>(set => ({
  effort: typeof localStorage === 'undefined' ? 'none' : readReasoningEffort(),
  setEffort: effort => {
    try { localStorage.setItem(KEY, effort) } catch { /* The current page still retains the selection. */ }
    set({ effort })
  },
}))
