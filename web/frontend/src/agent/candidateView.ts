import { create } from 'zustand'
import { decodeMesh } from '../api/mesh'
import type { BBox } from '../api/types'

export interface CandidateSnapshot {
  snapshot_sha256: string
  /** Present for small inline snapshots; large ones stay in the tab cache. */
  snapshot_base64?: string
}

export interface CandidateViewState {
  bounds: BBox | null
  mode: 'current' | 'candidate' | 'overlay'
  setMode: (mode: CandidateViewState['mode']) => void
  /** Label of the candidate currently drawn in the viewport, or null. */
  label: string | null
  digest: string | null
  /** How many candidates this session has shown, so the banner can say "updated". */
  revision: number
  meshes: ArrayBuffer[]
  baseMeshes: ArrayBuffer[]
  /** The candidate bytes, so the user can open it as a real model or save it. */
  snapshot: CandidateSnapshot | null
  /** True once the candidate became the tab's live (unsaved) model. */
  opened: boolean
  show: (item: { label: string; digest: string; meshes: ArrayBuffer[]; baseMeshes?: ArrayBuffer[]; snapshot: CandidateSnapshot }) => void
  /** Remember the workspace path the candidate was opened from. */
  openedPath: string | null
  markOpened: (path: string) => void
  clear: () => void
}

/**
 * The candidate the Agent is working on, drawn read-only on top of the live model.
 * Keeping it in a store (rather than the engine) is deliberate: the tab's own model
 * is never replaced until an approved apply.
 */
export const useCandidateView = create<CandidateViewState>((set) => ({
  bounds: null,
  mode: 'overlay',
  setMode: mode => set({ mode }),
  label: null,
  digest: null,
  revision: 0,
  meshes: [],
  baseMeshes: [],
  snapshot: null,
  opened: false,
  openedPath: null,
  show: ({ label, digest, meshes, baseMeshes = [], snapshot }) =>
    set((state) => ({ label, digest, meshes, baseMeshes, snapshot, bounds: meshBounds(meshes), mode: 'overlay', opened: false, openedPath: null, revision: state.revision + 1 })),
  markOpened: (path) => set({ opened: true, openedPath: path, meshes: [], baseMeshes: [], bounds: null }),
  clear: () => set({ label: null, digest: null, meshes: [], baseMeshes: [], bounds: null, snapshot: null, opened: false, openedPath: null, revision: 0 }),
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
