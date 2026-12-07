import { create } from 'zustand'
import { decodeMesh } from '../api/mesh'
import type { BBox } from '../api/types'
import type { CandidateConvergence, CandidateParmDiffRow } from '../kernel/transport/contractAdapter'
import type { ApplyBase, ApplyMode } from './candidateApply'

export interface CandidateSnapshot {
  snapshot_sha256: string
  candidate_ref?: string
  applyMode?: ApplyMode
  applyBase?: ApplyBase
  rebased?: boolean
  baseEpoch?: string
  baseRevision?: number
  hasAdvLinks?: boolean
  parmDiff?: CandidateParmDiffRow[]
  pinnedRespected?: boolean
  convergence?: CandidateConvergence
  flightCondition?: string
  /** Present for small inline snapshots; large ones stay in the tab cache. */
  snapshot_base64?: string
}

export interface CandidateGeometry {
  geom_id: string
  name: string
  type: string
  mesh_index: number
}

export interface CompareOverlayItem {
  id: string
  label: string
  digest: string
  color: string
  opacity: number
  visible: boolean
  wireframe: boolean
  meshes: ArrayBuffer[]
  bounds: BBox | null
}

const COMPARE_PALETTE = ['#38bdf8', '#f59e0b', '#34d399', '#e879f9']

export interface CandidateViewState {
  bounds: BBox | null
  mode: 'current' | 'candidate' | 'overlay'
  setMode: (mode: CandidateViewState['mode']) => void
  /** Label of the candidate currently drawn in the viewport, or null. */
  label: string | null
  digest: string | null
  /** How many candidates this session has shown, so the banner can say "updated". */
  revision: number
  /** Monotonic state generation bumped on show/clear/markOpened to fence async previews. */
  generation: number
  meshes: ArrayBuffer[]
  baseMeshes: ArrayBuffer[]
  /** Per-geom mapping for candidate meshes, used by part chips and highlighting. */
  geometryMeshes: CandidateGeometry[]
  highlightGeomId: string | null
  /** When set, camera fitting targets this part instead of the whole candidate. */
  focusBounds: BBox | null
  /** The candidate bytes, so the user can open it as a real model or save it. */
  snapshot: CandidateSnapshot | null
  /** True once the candidate became the tab's live (unsaved) model. */
  opened: boolean
  /** Multi-candidate / multi-revision 3D geometry comparison overlays (up to 4). */
  compareOverlays: CompareOverlayItem[]
  show: (item: { label: string; digest: string; meshes: ArrayBuffer[]; baseMeshes?: ArrayBuffer[]; geometryMeshes?: CandidateGeometry[]; snapshot: CandidateSnapshot }) => void
  addCompareOverlay: (item: { id?: string; label: string; digest: string; meshes: ArrayBuffer[]; wireframe?: boolean }) => void
  removeCompareOverlay: (id: string) => void
  toggleCompareOverlay: (id: string) => void
  setCompareOverlayOpacity: (id: string, opacity: number) => void
  clearCompareOverlays: () => void
  focusGeom: (geomId: string) => boolean
  /** Remember the workspace path the candidate was opened from. */
  openedPath: string | null
  markOpened: (path: string) => void
  markHasAdvLinks: (digest?: string) => void
  updateSnapshotMeta: (digest: string, patch: Partial<Pick<CandidateSnapshot, 'candidate_ref' | 'hasAdvLinks' | 'convergence' | 'flightCondition' | 'pinnedRespected' | 'parmDiff'>>) => void
  clear: () => void
}

/**
 * The candidate the Agent is working on, drawn read-only on top of the live model.
 * Keeping it in a store (rather than the engine) is deliberate: the tab's own model
 * is never replaced until an approved apply.
 */
export const useCandidateView = create<CandidateViewState>((set, get) => ({
  bounds: null,
  mode: 'overlay',
  setMode: mode => set({ mode }),
  label: null,
  digest: null,
  revision: 0,
  generation: 0,
  meshes: [],
  baseMeshes: [],
  geometryMeshes: [],
  highlightGeomId: null,
  focusBounds: null,
  snapshot: null,
  opened: false,
  openedPath: null,
  compareOverlays: [],
  show: ({ label, digest, meshes, baseMeshes = [], geometryMeshes = [], snapshot }) =>
    set((state) => ({ label, digest, meshes, baseMeshes, geometryMeshes, highlightGeomId: null, focusBounds: null, snapshot,
      bounds: meshBounds(meshes), mode: 'overlay', opened: false, openedPath: null, revision: state.revision + 1, generation: state.generation + 1 })),
  addCompareOverlay: ({ id, label, digest, meshes, wireframe = false }) =>
    set((state) => {
      const key = id ?? `cmp_${digest.slice(0, 10)}_${Date.now()}`
      const existing = state.compareOverlays.filter((o) => o.id !== key).slice(-3)
      const usedColors = new Set(existing.map((o) => o.color))
      const color = COMPARE_PALETTE.find((c) => !usedColors.has(c)) ?? COMPARE_PALETTE[existing.length % COMPARE_PALETTE.length]
      return {
        compareOverlays: [
          ...existing,
          { id: key, label, digest, color, opacity: 0.45, visible: true, wireframe, meshes, bounds: meshBounds(meshes) },
        ],
      }
    }),
  removeCompareOverlay: (id) =>
    set((state) => ({ compareOverlays: state.compareOverlays.filter((o) => o.id !== id) })),
  toggleCompareOverlay: (id) =>
    set((state) => ({
      compareOverlays: state.compareOverlays.map((o) => (o.id === id ? { ...o, visible: !o.visible } : o)),
    })),
  setCompareOverlayOpacity: (id, opacity) =>
    set((state) => ({
      compareOverlays: state.compareOverlays.map((o) =>
        o.id === id ? { ...o, opacity: Math.max(0.1, Math.min(1, opacity)) } : o,
      ),
    })),
  clearCompareOverlays: () => set({ compareOverlays: [] }),
  focusGeom: (geomId) => {
    const state = get()
    const geometry = state.geometryMeshes.find(item => item.geom_id === geomId)
    if (!geometry || !state.meshes[geometry.mesh_index]) return false
    set({ highlightGeomId: geomId, focusBounds: meshBounds([state.meshes[geometry.mesh_index]]),
      mode: state.baseMeshes.length ? 'overlay' : 'candidate' })
    return true
  },
  markOpened: (path) => set((state) => ({ opened: true, openedPath: path, meshes: [], baseMeshes: [], geometryMeshes: [], highlightGeomId: null, focusBounds: null, bounds: null, generation: state.generation + 1 })),
  markHasAdvLinks: (digest) =>
    set((state) => {
      if (!state.snapshot) return state
      if (digest && state.snapshot.snapshot_sha256 !== digest) return state
      return { snapshot: { ...state.snapshot, hasAdvLinks: true } }
    }),
  updateSnapshotMeta: (digest, patch) =>
    set((state) => {
      if (!state.snapshot || state.snapshot.snapshot_sha256 !== digest) return state
      return { snapshot: { ...state.snapshot, ...patch } }
    }),
  clear: () => set((state) => ({ label: null, digest: null, meshes: [], baseMeshes: [], geometryMeshes: [], highlightGeomId: null, focusBounds: null, bounds: null, snapshot: null, opened: false, openedPath: null, revision: 0, generation: state.generation + 1 })),
}))

function meshBounds(meshes: ArrayBuffer[]): BBox | null {
  const box: BBox = { min: [Infinity,Infinity,Infinity], max: [-Infinity,-Infinity,-Infinity] }
  for (const buffer of meshes) for (const surface of decodeMesh(buffer)) {
    for (let i=0; i<surface.positions.length; i+=3) {
      if (![surface.positions[i],surface.positions[i+1],surface.positions[i+2]].every(Number.isFinite)) continue
      for (let axis=0; axis<3; axis++) {
        box.min[axis] = Math.min(box.min[axis],surface.positions[i+axis])
        box.max[axis] = Math.max(box.max[axis],surface.positions[i+axis])
      }
    }
  }
  return Number.isFinite(box.min[0]) ? box : null
}
