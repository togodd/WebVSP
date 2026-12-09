import { create } from 'zustand'
import { api } from './api/client'
import type { GeomNode, ModelTree, ServerEvent, UndoState } from './api/types'
import { readStorage, writeStorage } from './lib/storage'
import { associateWorkspaceModel, clearWorkspaceModelAssociation, reconcileModelAssociation } from './workspace/modelAssociation'

/** Stable empty list: a selector returning a fresh [] each call re-renders forever. */
export const NO_GEOMS: GeomNode[] = []

export type DisplayMode = 'shaded' | 'wire' | 'both' | 'xray'
export interface ActiveViewSnapshot {
  name: string
  ortho: boolean
  dir: [number, number, number]
  target: [number, number, number]
}
export interface BlueprintUiSummary {
  projectId: string | null
  active: boolean
  views: string[]
  length_unit?: 'm' | 'ft' | 'native'
  consistency_ok?: boolean
}
export type ViewName =
  | 'top' | 'front' | 'left' | 'leftiso' | 'bottom' | 'rear' | 'right' | 'rightiso' | 'fit'
  // the model in the middle of the view, the zoom and direction kept (View > Center, C)
  | 'center'
  // relative moves (Blender numpad 2/4/6/8 and 9)
  | 'orbit-left' | 'orbit-right' | 'orbit-up' | 'orbit-down' | 'flip'


/** How the 3D view is split, as in desktop OpenVSP's Window menu. */
export type Layout = 'one' | 'twoH' | 'twoV' | 'four'

interface State {
  tree: ModelTree | null
  geomsById: Record<string, GeomNode>
  geomTypes: string[]
  selectedId: string | null
  /** Bumped per geom when its mesh must be refetched. */
  meshRev: Record<string, number>
  /** Bumped whenever parm values may have changed. */
  valuesRev: number
  /** Bumped when a geom's parm *structure* may have changed (sections added, etc). */
  schemaRev: number
  connected: boolean
  error: string | null
  lastAction: string | null
  displayMode: DisplayMode
  viewRequest: { name: ViewName; n: number }
  /** Bumped when every pane should frame the model again, each from its own view (a model
   *  loaded or replaced). View choices (viewRequest) go to the active pane only. */
  fitAll: number
  /** Orthographic (true) or perspective camera */
  ortho: boolean
  /** The ground grid is shown (remembered) */
  grid: boolean
  /** Calibrated 3-view Background3D blueprint planes are visible (including in candidate preview) */
  showBlueprints: boolean
  /** The 3D view's split (remembered) */
  layout: Layout
  /** Bounding sphere of the shown model, set when the view is fitted. */
  bounds: { center: [number, number, number]; size: [number, number, number]; radius: number } | null
  /** Last settled active viewport camera snapshot (published on OrbitControls end / view switch). */
  activeView: ActiveViewSnapshot | null
  /** Lightweight summary of calibrated project 3-view blueprints for live Agent UI context. */
  blueprintSummary: BlueprintUiSummary | null

  loadTree: () => Promise<void>
  select: (id: string | null) => void
  handleEvent: (e: ServerEvent) => void
  run: <T>(fn: () => Promise<T>) => Promise<T | undefined>
  setDisplayMode: (m: DisplayMode) => void
  requestView: (name: ViewName) => void
  /** Frame the model again in every pane. */
  refitAll: () => void
  toggleOrtho: () => void
  toggleGrid: () => void
  toggleBlueprints: () => void
  setShowBlueprints: (v: boolean) => void
  setLayout: (l: Layout) => void
  setConnected: (c: boolean) => void
  setBounds: (b: State['bounds']) => void
  setActiveView: (v: ActiveViewSnapshot | null) => void
  setBlueprintSummary: (b: BlueprintUiSummary | null) => void
  clearError: () => void
}

export const useStore = create<State>((set, get) => ({
  tree: null,
  geomsById: {},
  geomTypes: [],
  selectedId: null,
  meshRev: {},
  valuesRev: 0,
  schemaRev: 0,
  connected: false,
  error: null,
  lastAction: null,
  displayMode: 'both',
  viewRequest: { name: 'fit', n: 0 },
  fitAll: 0,
  ortho: readStorage('webvsp-ortho') === '1',
  bounds: null,
  activeView: null,
  blueprintSummary: null,

  loadTree: async () => {
    const [tree, types] = await Promise.all([api.model(), get().geomTypes.length ? null : api.geomTypes()])
    reconcileModelAssociation(tree)
    const geomsById = Object.fromEntries(tree.geoms.map((g) => [g.id, g]))
    const sel = get().selectedId
    const prev = get().tree
    // A different file (or the first geoms in an empty model) needs the camera re-fitted;
    // otherwise its clip planes and zoom still frame the previous model.
    const refit = !!prev && (prev.fileName !== tree.fileName || (prev.geoms.length === 0 && tree.geoms.length > 0))
    set({
      tree,
      geomsById,
      ...(types ? { geomTypes: types } : {}),
      selectedId: sel && geomsById[sel] ? sel : null,
    })
    if (refit) get().refitAll()
  },

  select: (id) => set({ selectedId: id }),

  handleEvent: (e) => {
    if (e.type === 'saved') {
      const tree = get().tree
      if (!tree) return
      // The engine reports the absolute workspace path; the page shows the name relative to /work.
      const display = e.fileName.startsWith('/work/') ? e.fileName.slice('/work/'.length) : e.fileName
      const next = { ...tree, fileName: display, rawFileName: e.fileName, dirty: false }
      set({ tree: next })
      if (e.fileName.startsWith('/work/')) associateWorkspaceModel(e.fileName, next)
      else clearWorkspaceModelAssociation()
      return
    }
    const meshRev = { ...get().meshRev }
    for (const id of e.changed) meshRev[id] = (meshRev[id] ?? 0) + 1
    for (const id of e.removed) delete meshRev[id]
    const tree = get().tree
    set({
      meshRev,
      valuesRev: get().valuesRev + 1,
      // Structural edits (sections, shapes, undo of those) arrive with a label.
      schemaRev: e.label ? get().schemaRev + 1 : get().schemaRev,
      lastAction: e.label ?? get().lastAction,
      tree: tree ? { ...tree, undo: e.undo as UndoState, rev: e.rev, dirty: true } : tree,
    })
    if (e.tree || e.label) void get().loadTree()
  },

  run: async (fn) => {
    try {
      const r = await fn()
      set({ error: null })
      return r
    } catch (err) {
      set({ error: err instanceof Error ? err.message : String(err) })
      return undefined
    }
  },

  setDisplayMode: (displayMode) => set({ displayMode }),
  requestView: (name) => set({ viewRequest: { name, n: get().viewRequest.n + 1 } }),
  refitAll: () => set({ fitAll: get().fitAll + 1 }),
  grid: readStorage('webvsp-grid') !== '0',
  showBlueprints: readStorage('webvsp-blueprints') !== '0',
  layout: (() => {
    const l = readStorage('webvsp-layout')
    return l === 'twoH' || l === 'twoV' || l === 'four' ? l : 'one'
  })(),
  setLayout: (layout) => {
    writeStorage('webvsp-layout', layout)
    set({ layout })
  },
  toggleGrid: () => {
    const grid = !get().grid
    writeStorage('webvsp-grid', grid ? '1' : '0')
    set({ grid })
  },
  toggleBlueprints: () => {
    const showBlueprints = !get().showBlueprints
    writeStorage('webvsp-blueprints', showBlueprints ? '1' : '0')
    set({ showBlueprints })
  },
  setShowBlueprints: (showBlueprints) => {
    writeStorage('webvsp-blueprints', showBlueprints ? '1' : '0')
    set({ showBlueprints })
  },
  toggleOrtho: () => {
    const ortho = !get().ortho
    writeStorage('webvsp-ortho', ortho ? '1' : '0')
    set({ ortho })
  },
  setConnected: (connected) => set({ connected }),
  setBounds: (bounds) => set({ bounds }),
  setActiveView: (activeView) => set({ activeView }),
  setBlueprintSummary: (blueprintSummary) => set({ blueprintSummary }),
  clearError: () => set({ error: null }),
}))
