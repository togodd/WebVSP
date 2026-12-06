/** Domain Ledger Store: single owner for ProjectLedger, rollback, and A/B node comparison. */
import { create } from 'zustand'
import {
  ledgerClient,
  type LedgerNodeCompare,
  type ProjectLedger,
} from '../../agent/transport/ledgerClient'

interface LedgerStoreState {
  projectId: string | null
  ledger: ProjectLedger | null
  loading: boolean
  error: string
  comparison: LedgerNodeCompare | null
  comparing: boolean
  refresh: (projectId: string) => Promise<void>
  rollback: (projectId: string, candidateRef: string, note?: string) => Promise<ProjectLedger | null>
  compareNodes: (projectId: string, candidateA: string, candidateB: string) => Promise<LedgerNodeCompare | null>
  clearComparison: () => void
  reset: () => void
}

export const useLedgerStore = create<LedgerStoreState>((set) => ({
  projectId: null,
  ledger: null,
  loading: false,
  error: '',
  comparison: null,
  comparing: false,

  refresh: async (projectId) => {
    if (!projectId) return
    set({ loading: true, projectId })
    try {
      const ledger = await ledgerClient.get(projectId)
      set({ ledger, loading: false, error: '' })
    } catch (err) {
      set({ loading: false, error: err instanceof Error ? err.message : String(err) })
    }
  },

  rollback: async (projectId, candidateRef, note) => {
    if (!projectId) return null
    set({ loading: true })
    try {
      const ledger = await ledgerClient.rollback(projectId, candidateRef, note)
      set({ ledger, loading: false, error: '', comparison: null })
      return ledger
    } catch (err) {
      set({ loading: false, error: err instanceof Error ? err.message : String(err) })
      return null
    }
  },

  compareNodes: async (projectId, candidateA, candidateB) => {
    if (!projectId) return null
    set({ comparing: true })
    try {
      const comparison = await ledgerClient.compareNodes(projectId, candidateA, candidateB)
      set({ comparison, comparing: false })
      return comparison
    } catch (err) {
      set({ comparing: false, error: err instanceof Error ? err.message : String(err) })
      return null
    }
  },

  clearComparison: () => set({ comparison: null }),
  reset: () => set({ projectId: null, ledger: null, loading: false, error: '', comparison: null }),
}))
