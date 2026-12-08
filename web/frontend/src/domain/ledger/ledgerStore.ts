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
  runSweep: (projectId: string, payload: Record<string, unknown>) => Promise<ProjectLedger | null>
  runTradeoff: (projectId: string, body: Record<string, unknown>) => Promise<ProjectLedger | null>
  importExternalCsv: (projectId: string, body: Record<string, unknown>) => Promise<ProjectLedger | null>
  rollback: (projectId: string, candidateRef: string, note?: string) => Promise<ProjectLedger | null>
  compareNodes: (projectId: string, candidateA: string, candidateB: string) => Promise<LedgerNodeCompare | null>
  clearError: () => void
  clearComparison: () => void
  reset: () => void
}

let ledgerRefreshGen = 0
let compareNodesGen = 0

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
    const gen = ++ledgerRefreshGen
    set({ loading: true, projectId })
    try {
      const ledger = await ledgerClient.get(projectId)
      if (gen !== ledgerRefreshGen || get().projectId !== projectId) return null
      set({ ledger, loading: false, error: '' })
      return ledger
    } catch (err) {
      if (gen !== ledgerRefreshGen || get().projectId !== projectId) return null
      set({ loading: false, error: err instanceof Error ? err.message : String(err) })
      return null
    }
  },

  runAction: async (projectId, action) => {
    if (!projectId) return null
    const prevProjectId = get().projectId
    const gen = ++ledgerRefreshGen
    set({ saving: true, error: '', projectId })
    try {
      let current = prevProjectId === projectId ? get().ledger : null
      if (!current) {
        current = await ledgerClient.get(projectId)
        if (gen !== ledgerRefreshGen || get().projectId !== projectId) return null
      }
      const next = await action(current.version)
      if (gen !== ledgerRefreshGen || get().projectId !== projectId) return null
      set({ ledger: next, saving: false, error: '' })
      return next
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err)
      // On version conflict, re-sync latest ledger once and retry cleanly
      if (/Ledger version (changed|conflict)/i.test(msg)) {
        try {
          const fresh = await ledgerClient.get(projectId)
          if (gen !== ledgerRefreshGen || get().projectId !== projectId) return null
          const retried = await action(fresh.version)
          if (gen !== ledgerRefreshGen || get().projectId !== projectId) return null
          set({ ledger: retried, saving: false, error: '' })
          return retried
        } catch (retryErr) {
          if (gen === ledgerRefreshGen && get().projectId === projectId) {
            set({ saving: false, error: retryErr instanceof Error ? retryErr.message : String(retryErr) })
          }
          return null
        }
      }
      if (gen === ledgerRefreshGen && get().projectId === projectId) set({ saving: false, error: msg })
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

  runSweep: (projectId, payload) =>
    get().runAction(projectId, (version) => ledgerClient.sweep(projectId, { version, ...payload })),

  runTradeoff: (projectId, body) =>
    get().runAction(projectId, (version) => ledgerClient.tradeoff(projectId, { version, ...body })),

  importExternalCsv: (projectId, body) =>
    get().runAction(projectId, (version) => ledgerClient.importCsv(projectId, { version, ...body })),

  rollback: async (projectId, candidateRef, note) => {
    if (!projectId) return null
    const gen = ++ledgerRefreshGen
    set({ loading: true, projectId })
    try {
      const ledger = await ledgerClient.rollback(projectId, candidateRef, note)
      if (gen !== ledgerRefreshGen || get().projectId !== projectId) return null
      set({ ledger, loading: false, error: '', comparison: null })
      return ledger
    } catch (err) {
      if (gen === ledgerRefreshGen && get().projectId === projectId) {
        set({ loading: false, error: err instanceof Error ? err.message : String(err) })
      }
      return null
    }
  },

  compareNodes: async (projectId, candidateA, candidateB) => {
    if (!projectId) return null
    const gen = ++compareNodesGen
    set({ comparing: true })
    try {
      const comparison = await ledgerClient.compareNodes(projectId, candidateA, candidateB)
      if (gen !== compareNodesGen || get().projectId !== projectId) return null
      set({ comparison, comparing: false })
      return comparison
    } catch (err) {
      if (gen === compareNodesGen && get().projectId === projectId) {
        set({ comparing: false, error: err instanceof Error ? err.message : String(err) })
      }
      return null
    }
  },

  clearError: () => set({ error: '' }),
  clearComparison: () => set({ comparison: null }),
  reset: () => {
    ++ledgerRefreshGen
    ++compareNodesGen
    set({ projectId: null, ledger: null, loading: false, saving: false, error: '', comparison: null, comparing: false })
  },
}))
