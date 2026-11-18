import { create } from 'zustand'

export const WORKSPACE_ROOT = '/work'

/** Canonical user paths only; runtime files outside this tree are not persisted. */
export function workspacePath(path: string): string {
  const value = path.startsWith('/') ? path : `${WORKSPACE_ROOT}/${path}`
  if (!value.startsWith(`${WORKSPACE_ROOT}/`) || /[\\\0]/.test(value) ||
      value.slice(WORKSPACE_ROOT.length + 1).split('/').some(part => !part || part === '.' || part === '..')) {
    throw new Error('Expected a file or directory inside /work')
  }
  return value
}

export interface WorkspaceFs {
  readdir(path: string): string[]
  stat(path: string): { mode: number; size: number; mtime: Date; ino?: number; ctime?: Date }
  lstat?(path: string): ReturnType<WorkspaceFs['stat']>
  mkdirTree(path: string): void
  readFile(path: string): Uint8Array
  writeFile(path: string, data: Uint8Array): void
  utime?(path: string, atime: number, mtime: number): void
}

interface StoredEntry {
  path: string
  bytes?: Uint8Array<ArrayBuffer>
  mtime: number
}

interface WorkspaceState {
  state: 'loading' | 'ready' | 'saving' | 'error' | 'readonly'
  error: string | null
}

export const useWorkspacePersistence = create<WorkspaceState>(() => ({ state: 'loading', error: null }))
const status = (state: WorkspaceState['state'], error: string | null = null) => useWorkspacePersistence.setState({ state, error })
const FILES = 'files'
const META = 'meta'
const REV = 'revision'

class AnotherTabError extends Error {}

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('webvsp-workspace', 1)
    request.onupgradeneeded = () => {
      request.result.createObjectStore(FILES, { keyPath: 'path' })
      request.result.createObjectStore(META)
    }
    request.onerror = () => reject(request.error)
    request.onblocked = () => reject(new Error('Workspace database is blocked'))
    request.onsuccess = () => {
      request.result.onversionchange = () => request.result.close()
      resolve(request.result)
    }
  })
}

function restoreEntries(db: IDBDatabase): Promise<{ entries: StoredEntry[]; revision: number }> {
  return new Promise((resolve, reject) => {
    const tx = db.transaction([FILES, META])
    const entries = tx.objectStore(FILES).getAll()
    const revision = tx.objectStore(META).get(REV)
    tx.oncomplete = () => resolve({ entries: entries.result, revision: revision.result ?? 0 })
    tx.onabort = () => reject(tx.error ?? new Error('Could not read the workspace'))
  })
}

function commit(db: IDBDatabase, expected: number, updates: StoredEntry[], deletions: string[]): Promise<number> {
  return new Promise((resolve, reject) => {
    const tx = db.transaction([FILES, META], 'readwrite')
    const meta = tx.objectStore(META)
    const check = meta.get(REV)
    let conflict = false
    tx.onabort = () => reject(conflict ? new AnotherTabError('Workspace changed in another tab. Download any unsaved files before reloading.') : tx.error ?? new Error('Could not persist workspace'))
    tx.oncomplete = () => resolve(expected + 1)
    check.onsuccess = () => {
      if ((check.result ?? 0) !== expected) { conflict = true; tx.abort(); return }
      try {
        const files = tx.objectStore(FILES)
        for (const path of deletions) files.delete(path)
        for (const file of updates) files.put(file)
        meta.put(expected + 1, REV)
      } catch (error) {
        tx.abort()
        reject(error)
      }
    }
  })
}

function list(fs: WorkspaceFs) {
  const entries = new Map<string, { stamp: string; file: boolean; mtime: number }>()
  const dirs = [WORKSPACE_ROOT]
  while (dirs.length) {
    const dir = dirs.pop()!
    for (const name of fs.readdir(dir)) {
      if (name === '.' || name === '..') continue
      const path = workspacePath(`${dir}/${name}`)
      const st = (fs.lstat ?? fs.stat).call(fs, path)
      const type = st.mode & 0o170000
      if (type !== 0o040000 && type !== 0o100000) continue
      const file = type === 0o100000
      const mtime = st.mtime.getTime()
      entries.set(path, { stamp: file ? `${mtime}:${st.ctime?.getTime()}:${st.size}:${st.ino}` : 'dir', file, mtime })
      if (!file) dirs.push(path)
    }
  }
  return entries
}

/** Persist completed writes from the single live WASM filesystem. Each commit is
 * atomic, and a stale tab cannot overwrite another tab's committed revision. */
export async function createWorkspacePersistence(fs: WorkspaceFs) {
  let db: IDBDatabase | undefined
  let revision = 0
  let baseline = new Map<string, { stamp: string }>()
  let conflict = false
  let restoreError: unknown
  if (typeof indexedDB === 'undefined' && typeof window === 'undefined') return { blocked: false, save: async (_force = false) => {} }
  try {
    db = await openDb()
    const stored = await restoreEntries(db)
    revision = stored.revision
    for (const entry of stored.entries) workspacePath(entry.path)
    for (const entry of stored.entries) {
      if (entry.bytes === undefined) fs.mkdirTree(entry.path)
      else {
        fs.mkdirTree(entry.path.slice(0, entry.path.lastIndexOf('/')))
        fs.writeFile(entry.path, entry.bytes)
        if (Number.isFinite(entry.mtime)) fs.utime?.(entry.path, entry.mtime, entry.mtime)
      }
    }
    baseline = list(fs)
    status('ready')
  } catch (error) {
    db?.close()
    db = undefined
    restoreError = error
    status('error', error instanceof Error ? error.message : String(error))
  }
  let queue: Promise<void> = Promise.resolve()
  return {
    get blocked() { return !db || conflict },
    save(force = false): Promise<void> {
      const task = queue.then(async () => {
        if (!db) throw restoreError ?? new Error('Workspace storage unavailable')
        if (conflict) throw new AnotherTabError('Workspace changed in another tab')
        const current = list(fs)
        const deletions = [...baseline.keys()].filter(path => !current.has(path))
        const updates: StoredEntry[] = []
        for (const [path, entry] of current) {
          if (baseline.get(path)?.stamp === entry.stamp && !(force && entry.file)) continue
          updates.push({ path, mtime: entry.mtime, ...(entry.file ? { bytes: new Uint8Array(fs.readFile(path)) } : {}) })
        }
        if (!updates.length && !deletions.length) return
        status('saving')
        revision = await commit(db, revision, updates, deletions)
        baseline = current
        status('ready')
      }).catch(error => {
        conflict ||= error instanceof AnotherTabError
        status(conflict ? 'readonly' : 'error', error instanceof Error ? error.message : String(error))
        throw error
      })
      queue = task.catch(() => {})
      return task
    },
  }
}
