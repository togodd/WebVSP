import { create } from 'zustand'
import type { ComponentDomain } from './componentCatalog.generated'

export type ComponentParamValue = number | string | boolean
export type ComponentSource = 'catalog' | 'airfoil' | 'reference' | 'saved'

export interface InstalledComponentRecord {
  installation_id: string
  component_id: string
  version?: string
  name: string
  domain?: ComponentDomain
  geom_ids: string[]
  parent_id?: string | null
  params: Record<string, ComponentParamValue>
  source: ComponentSource
  installed_at: number
}

interface ComponentManifestState {
  modelEpoch: string | null
  records: InstalledComponentRecord[]
  reconcileEpoch: (modelEpoch: string | null | undefined, existingGeomIds?: Iterable<string>) => void
  recordInsertion: (record: InstalledComponentRecord) => void
  pruneGeomIds: (existingGeomIds: Iterable<string>) => void
  clear: () => void
}

function normalizedEpoch(modelEpoch: string | null | undefined): string | null {
  return typeof modelEpoch === 'string' && modelEpoch ? modelEpoch : null
}

function existingIdSet(existingGeomIds: Iterable<string>): Set<string> {
  return existingGeomIds instanceof Set ? existingGeomIds : new Set(existingGeomIds)
}

function pruneRecords(
  records: InstalledComponentRecord[],
  existingGeomIds: Iterable<string>,
): InstalledComponentRecord[] {
  const existing = existingIdSet(existingGeomIds)
  return records.flatMap((record) => {
    const geomIds = record.geom_ids.filter((id) => existing.has(id))
    return geomIds.length ? [{ ...record, geom_ids: geomIds }] : []
  })
}

/** Semantic provenance for components inserted into the current native model epoch. */
export const useComponentManifestStore = create<ComponentManifestState>((set, get) => ({
  modelEpoch: null,
  records: [],

  reconcileEpoch: (modelEpoch, existingGeomIds) => {
    const epoch = normalizedEpoch(modelEpoch)
    if (get().modelEpoch !== epoch) {
      set({ modelEpoch: epoch, records: [] })
      return
    }
    if (existingGeomIds) {
      set((state) => ({ records: pruneRecords(state.records, existingGeomIds) }))
    }
  },

  recordInsertion: (record) => {
    const geomIds = [...new Set(record.geom_ids.filter((id) => typeof id === 'string' && id.length > 0))]
    if (!geomIds.length) return
    const next: InstalledComponentRecord = {
      ...record,
      geom_ids: geomIds,
      installed_at: Number.isFinite(record.installed_at) ? record.installed_at : Date.now(),
    }
    set((state) => ({
      records: [...state.records.filter((item) => item.installation_id !== next.installation_id), next],
    }))
  },

  pruneGeomIds: (existingGeomIds) => {
    set((state) => ({ records: pruneRecords(state.records, existingGeomIds) }))
  },

  clear: () => set({ modelEpoch: null, records: [] }),
}))
