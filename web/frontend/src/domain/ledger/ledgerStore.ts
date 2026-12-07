/** Domain Ledger Store: single owner for ProjectLedger, non-AI engineering actions, rollback, and A/B node comparison. */
import { create } from 'zustand'
import {
  ledgerClient,
  type LedgerNodeCompare,
  type ProjectLedger,
} from '../../agent/transport/ledgerClient'

type LedgerActionFn = (version: number) => Promise<ProjectLedger>

interface LedgerStoreState {
  projectId: string | null
  ledger: ProjectLedger | null
  loading: boolean
  saving: boolean
  error: string
  comparison: LedgerNodeCompare | null
  comparing: boolean
  refresh: (projectId: string) => Promise<ProjectLedger | null>
  runAction: (projectId: string, action: LedgerActionFn) => Promise<ProjectLedger | null>
  updateLedger: (projectId: string, patch: Record<string, unknown>) => Promise<ProjectLedger | null>
  runScreen: (projectId: string, payload: Record<string, unknown>) => Promise<ProjectLedger | null>
  runAirfoil: (projectId: string, airfoil: Record<string, unknown>) => Promise<ProjectLedger | null>
  runLoadsWeight: (projectId: string, loads: Record<string, unknown>) => Promise<ProjectLedger | null>
  runDynamics: (projectId: string, dynamics?: Record<string, unknown>) => Promise<ProjectLedger | null>
  runPerformance: (projectId: string, performance: Record<string, unknown>) => Promise<ProjectLedger | null>
  runTradeoff: (projectId: string, body: Record<string, unknown>) => Promise<ProjectLedger | null>
  importExternalCsv: (projectId: string, body: Record<string, unknown>) => Promise<ProjectLedger | null>
  rollback: (projectId: string, candidateRef: string, note?: string) => Promise<ProjectLedger | null>
  compareNodes: (projectId: string, candidateA: string, candidateB: string) => Promise<LedgerNodeCompare | null>
  clearError: () => void
  clearComparison: () => void
  reset: () => void
}

export const useLedgerStore = create<LedgerStoreState>((set, get) => ({
  projectId: null,
  ledger: null,
  loading: false,
  saving: false,
  error: '',
  comparison: null,
  comparing: false,

  refresh: async (projectId) => {
    if (!projectId) return null
    set({ loading: true, projectId })
    try {
      const ledger = await ledgerClient.get(projectId)
      set({ ledger, loading: false, error: '' })
      return ledger
    } catch (err) {
      set({ loading: false, error: err instanceof Error ? err.message : String(err) })
      return null
    }
  },

  runAction: async (projectId, action) => {
    if (!projectId) return null
    set({ saving: true, error: '', projectId })
    try {
      let current = get().ledger
      if (!current || get().projectId !== projectId) {
        current = await ledgerClient.get(projectId)
      }
      const next = await action(current.version)
      set({ ledger: next, saving: false, error: '' })
      return next
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err)
      // On version conflict, re-sync latest ledger once and retry cleanly
      if (/Ledger version changed/i.test(msg)) {
        try {
          const fresh = await ledgerClient.get(projectId)
          const retried = await action(fresh.version)
          set({ ledger: retried, saving: false, error: '' })
          return retried
        } catch (retryErr) {
          set({ saving: false, error: retryErr instanceof Error ? retryErr.message : String(retryErr) })
          return null
        }
      }
      set({ saving: false, error: msg })
      return null
    }
  },

  updateLedger: (projectId, patch) =>
    get().runAction(projectId, (version) => ledgerClient.update(projectId, { version, ...patch })),

  runScreen: (projectId, payload) =>
    get().runAction(projectId, (version) => ledgerClient.screen(projectId, { version, ...payload })),

  runAirfoil: (projectId, airfoil) =>
    get().runAction(projectId, (version) => ledgerClient.airfoil(projectId, { version, airfoil })),

  runLoadsWeight: (projectId, loads) =>
    get().runAction(projectId, (version) => ledgerClient.loadsWeight(projectId, { version, loads })),

  runDynamics: (projectId, dynamics) =>
    get().runAction(projectId, (version) =>
      ledgerClient.dynamics(projectId, dynamics ? { version, dynamics } : { version }),
    ),

  runPerformance: (projectId, performance) =>
    get().runAction(projectId, (version) => ledgerClient.performance(projectId, { version, performance })),

  runTradeoff: (projectId, body) =>
    get().runAction(projectId, (version) => ledgerClient.tradeoff(projectId, { version, ...body })),

  importExternalCsv: (projectId, body) =>
    get().runAction(projectId, (version) => ledgerClient.importCsv(projectId, { version, ...body })),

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

  clearError: () => set({ error: '' }),
  clearComparison: () => set({ comparison: null }),
  reset: () => set({ projectId: null, ledger: null, loading: false, saving: false, error: '', comparison: null }),
}))
