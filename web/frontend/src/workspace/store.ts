// State for the workspace panel: the open flag, the file list and the filters.
//
// The list is read from the engine on demand and while the workspace panel is
// open. Polling is deliberately silent: solver runs and scripts can write files
// while the user is working, but a refresh must not erase a status message or
// interrupt a download/delete operation.
import { create } from 'zustand'
import { deferredMessage, type DeferredMessage } from '../i18n'
import {
  computeRenamedAssociationPath,
  markWorkspaceModelDeleted,
  renameWorkspaceModelAssociation,
  useModelAssociation,
} from './modelAssociation'
import { engineMakeDir, engineRenamePath, setEngineModelFileName } from '../api/wasmEngine'
import { WORKSPACE_ROOT } from '../api/workspacePath'
import {
  deleteWorkspaceFile,
  downloadWorkspaceFile,
  listWorkspace,
  type WorkspaceFile,
} from '../api/workspaceFiles'

export type SortKey = 'name' | 'size' | 'time'

interface WorkspaceState {
  open: boolean
  /** The folder the list shows; always inside the workspace. */
  root: string
  files: WorkspaceFile[]
  query: string
  sort: SortKey
  /** Sort direction; descending reverses the selected primary key. */
  descending: boolean
  busy: boolean
  message: DeferredMessage
  loaded: boolean
  recentPaths: readonly string[]
  locatedPath: string | null
  toggle: () => void
  setOpen: (open: boolean) => void
  close: () => void
  refresh: (preserveMessage?: boolean) => Promise<void>
  refreshFromAgent: (paths: string[]) => Promise<void>
  locate: (path: string) => Promise<void>
  setQuery: (query: string) => void
  setSort: (sort: SortKey) => void
  /** Show another workspace folder (a folder row or the breadcrumb). */
  enter: (path: string) => Promise<void>
  /** Go up one folder; the workspace root is the ceiling. */
  up: () => Promise<void>
  download: (file: WorkspaceFile) => Promise<void>
  remove: (file: WorkspaceFile) => Promise<void>
  mkdir: (folderName: string) => Promise<boolean>
  rename: (file: WorkspaceFile, newName: string) => Promise<boolean>
}

const modelAssociationPath = () => useModelAssociation.getState().path

let seq = 0
let operation = 0
let listTail: Promise<unknown> = Promise.resolve()
let timer: ReturnType<typeof setTimeout> | undefined
let generation = 0
let highlightTimer: ReturnType<typeof setTimeout> | undefined

function highlight(paths: string[]) {
  if (!paths.length) return
  const recent = new Set([...paths, ...useWorkspaceFiles.getState().recentPaths])
  useWorkspaceFiles.setState({ recentPaths: [...recent].slice(0, 32) })
  clearTimeout(highlightTimer)
  highlightTimer = setTimeout(() => {
    useWorkspaceFiles.setState({ recentPaths: [] })
    highlightTimer = undefined
  }, 5000)
}

// Serialize all listings, including manual and post-delete refreshes.
function listSerial(root: string): Promise<WorkspaceFile[]> {
  const result = listTail.then(() => listWorkspace(root))
  listTail = result.catch(() => {})
  return result
}

function visible(): boolean {
  return typeof document === 'undefined' || document.visibilityState !== 'hidden'
}

function stopPolling() {
  generation++
  if (timer !== undefined) clearTimeout(timer)
  timer = undefined
  if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', onVisibility)
}

function onVisibility() {
  generation++
  if (timer !== undefined) clearTimeout(timer)
  timer = undefined
  if (visible() && useWorkspaceFiles.getState().open) void poll(generation)
}

async function poll(run: number) {
  if (run !== generation || !useWorkspaceFiles.getState().open || !visible()) return
  if (!useWorkspaceFiles.getState().busy) {
    const token = seq
    try {
      const files = await listSerial(useWorkspaceFiles.getState().root)
      if (run === generation && token === seq && useWorkspaceFiles.getState().open && visible()) {
        useWorkspaceFiles.setState({ files, loaded: true })
      }
    } catch {
      // Automatic refresh is silent; manual refresh reports errors.
    }
  }
  if (run === generation && useWorkspaceFiles.getState().open && visible()) {
    timer = setTimeout(() => { timer = undefined; void poll(run) }, 1000)
  }
}

function startPolling() {
  stopPolling()
  if (typeof document !== 'undefined') document.addEventListener('visibilitychange', onVisibility)
  if (visible()) void poll(generation)
}

export const useWorkspaceFiles = create<WorkspaceState>((set, get) => ({
  open: false,
  root: WORKSPACE_ROOT,
  files: [],
  query: '',
  sort: 'name',
  descending: false,
  busy: false,
  message: '',
  loaded: false,
  recentPaths: [],
  locatedPath: null,

  toggle: () => get().setOpen(!get().open),

  setOpen: (open) => {
    if (open === get().open) return
    set({ open })
    if (open) startPolling()
    else stopPolling()
  },

  close: () => get().setOpen(false),

  refresh: async (preserveMessage = false) => {
    const token = ++seq
    const owner = ++operation
    const priorMessage = get().message
    set({ busy: true, ...(preserveMessage ? {} : { message: '' }) })
    try {
      const files = await listSerial(get().root)
      if (token !== seq || owner !== operation) return
      set({ files, loaded: true, busy: false, message: preserveMessage ? priorMessage : (files.length ? '' : deferredMessage('workspace.empty')) })
    } catch (error) {
      if (token !== seq || owner !== operation) return
      set({ busy: false, message: deferredMessage('workspace.operationFailed', { error: error instanceof Error ? error.message : String(error) }) })
    }
  },

  refreshFromAgent: async (paths) => {
    highlight(paths)
    const token = seq
    const { root } = get()
    try {
      const files = await listSerial(root)
      if (token === seq && get().root === root) set({ files, loaded: true })
    } catch {
      // Keep the current listing and status. A normal refresh can retry the read.
    }
  },

  locate: async (path) => {
    set({ query: '', locatedPath: null })
    await get().enter(path.slice(0, path.lastIndexOf('/')))
    if (get().files.some(file => file.path === path)) {
      highlight([path])
      set({ locatedPath: path })
    }
  },

  setQuery: (query) => set({ query }),

  enter: async (path) => {
    if (!path.startsWith(WORKSPACE_ROOT)) return
    set({ root: path, files: [], loaded: false })
    await get().refresh(true)
  },

  up: async () => {
    const root = get().root
    if (root === WORKSPACE_ROOT) return
    const parent = root.slice(0, root.lastIndexOf('/')) || WORKSPACE_ROOT
    await get().enter(parent)
  },

  setSort: (sort) => {
    const { sort: current, descending } = get()
    if (sort === current) return set({ descending: !descending })
    set({ sort, descending: sort !== 'name' })
  },

  download: async (file) => {
    const owner = ++operation
    ++seq
    set({ busy: true, message: deferredMessage('workspace.downloading', { name: file.name }) })
    try {
      await downloadWorkspaceFile(file)
      if (owner === operation) set({ busy: false, message: deferredMessage('workspace.downloaded', { name: file.name }) })
    } catch (error) {
      if (owner === operation) set({ busy: false, message: deferredMessage('workspace.operationFailed', { error: error instanceof Error ? error.message : String(error) }) })
    }
  },

  remove: async (file) => {
    const owner = ++operation
    ++seq // Invalidate listings started before the deletion.
    set({ busy: true })
    try {
      await deleteWorkspaceFile(file)
      const associated = modelAssociationPath()
      if (associated && (associated === file.path || (file.isDir && associated.startsWith(`${file.path}/`)))) {
        markWorkspaceModelDeleted(associated)
      }
      ++seq // Also invalidate listings started while deletion was pending.
      const files = await listSerial(get().root)
      if (owner === operation) set({ files, loaded: true, busy: false, message: deferredMessage('workspace.deleted', { name: file.name }) })
    } catch (error) {
      if (owner === operation) set({ busy: false, message: deferredMessage('workspace.operationFailed', { error: error instanceof Error ? error.message : String(error) }) })
    }
  },

  mkdir: async (folderName) => {
    const clean = folderName.trim().replace(/^\/+|\/+$/g, '')
    if (!clean || clean.includes('/') || clean === '.' || clean === '..') return false
    const owner = ++operation
    ++seq
    set({ busy: true })
    try {
      const target = `${get().root}/${clean}`
      await engineMakeDir(target)
      const files = await listSerial(get().root)
      if (owner === operation) set({ files, loaded: true, busy: false, message: '' })
      return true
    } catch (error) {
      if (owner === operation) set({ busy: false, message: deferredMessage('workspace.operationFailed', { error: error instanceof Error ? error.message : String(error) }) })
      return false
    }
  },

  rename: async (file, newName) => {
    const clean = newName.trim().replace(/^\/+|\/+$/g, '')
    if (!clean || clean.includes('/') || clean === '.' || clean === '..' || clean === file.name) return false
    const owner = ++operation
    ++seq
    set({ busy: true })
    try {
      const dir = file.path.slice(0, file.path.lastIndexOf('/')) || WORKSPACE_ROOT
      const nextPath = `${dir}/${clean}`
      await engineRenamePath(file.path, nextPath)
      const nextAssociated = computeRenamedAssociationPath(file.path, nextPath)
      if (nextAssociated !== null) {
        const previousAssociated = useModelAssociation.getState().path
        try {
          await setEngineModelFileName(nextAssociated)
          renameWorkspaceModelAssociation(file.path, nextPath)
        } catch (err) {
          if (previousAssociated) markWorkspaceModelDeleted(previousAssociated)
          throw err
        }
      }
      const files = await listSerial(get().root)
      if (owner === operation) set({ files, loaded: true, busy: false, message: '' })
      return true
    } catch (error) {
      if (owner === operation) set({ busy: false, message: deferredMessage('workspace.operationFailed', { error: error instanceof Error ? error.message : String(error) }) })
      return false
    }
  },
}))

/** The fields the list filter needs; keep in step with the store. */
export interface FilterState { files: WorkspaceFile[]; query: string; sort: SortKey; descending: boolean }

/** Apply the panel's filter and sort order. */
export function visibleFiles(state: FilterState): WorkspaceFile[] {
  const needle = state.query.trim().toLowerCase()
  const filtered = needle ? state.files.filter((f) => f.rel.toLowerCase().includes(needle)) : state.files.slice()
  const compareName = (a: WorkspaceFile, b: WorkspaceFile) => {
    const byRelativePath = a.rel.localeCompare(b.rel, undefined, { numeric: true, sensitivity: 'base' })
    // Base sensitivity and numeric comparison can treat distinct paths as equal.
    return byRelativePath || (a.rel < b.rel ? -1 : a.rel > b.rel ? 1 : 0)
  }
  const sign = state.descending ? -1 : 1
  filtered.sort((a, b) => {
    if (a.isDir !== b.isDir) return a.isDir ? -1 : 1
    let primary = 0
    if (state.sort === 'size') primary = a.size - b.size
    else if (state.sort === 'time') primary = a.mtime - b.mtime
    else primary = compareName(a, b)

    // Reverse only the selected key. Equal size/mtime entries always use the
    // same ascending name order, making results deterministic in either direction.
    if (primary !== 0) return primary * sign
    return state.sort === 'name' ? 0 : compareName(a, b)
  })
  return filtered
}
