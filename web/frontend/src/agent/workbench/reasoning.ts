import { create } from 'zustand'

export const REASONING_EFFORTS = ['none', 'low', 'medium'] as const
export type ReasoningEffort = typeof REASONING_EFFORTS[number]
const KEY = 'webvsp.agent.reasoning-effort'

export function parseReasoningEffort(value: unknown): ReasoningEffort | null {
  return value === 'none' || value === 'low' || value === 'medium' ? value : null
}

export function readStoredReasoningEffort(storage?: Pick<Storage, 'getItem'>): ReasoningEffort | null {
  try {
    return parseReasoningEffort((storage ?? globalThis.localStorage)?.getItem(KEY))
  } catch {
    return null
  }
}

export function readReasoningEffort(storage?: Pick<Storage, 'getItem'>): ReasoningEffort {
  return readStoredReasoningEffort(storage) ?? 'none'
}

const initialStored = readStoredReasoningEffort()

export const useReasoning = create<{
  effort: ReasoningEffort
  userSelected: boolean
  setEffort: (effort: ReasoningEffort) => void
  syncServerDefault: (effort: unknown) => void
}>((set, get) => ({
  effort: initialStored ?? 'none',
  userSelected: initialStored !== null,
  setEffort: effort => {
    try { localStorage.setItem(KEY, effort) } catch { /* The current page still retains the selection. */ }
    set({ effort, userSelected: true })
  },
  syncServerDefault: effort => {
    if (get().userSelected) return
    const parsed = parseReasoningEffort(effort)
    if (parsed && get().effort !== parsed) {
      set({ effort: parsed })
    }
  },
}))
