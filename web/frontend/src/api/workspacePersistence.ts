import { create } from 'zustand'
import { FS_ERRNO } from '../dualWasmProbe/sharedFsProtocol'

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

export interface WorkspaceTrashFile extends StoredEntry {
  bytes: Uint8Array<ArrayBuffer>
}

/** The original authority is durable; restore is scoped to project/workspace,
 * while applying/replaying a plan also requires the same run and owner generation. */
export interface WorkspaceChangeOwner {
  projectId: string
  workspaceId: string
  ownerToken: string
  ownerRevision: string | number
  runId: string
}

export interface WorkspaceStoredReceipt {
  id: string
  owner: WorkspaceChangeOwner
  state: 'trashed' | 'restored' | 'no_change'
  fileCount: number
  paths?: string[]
  revision: number
  /** Counts and versions describe the durable operation, including after a replay. */
  remainingCount: number
  trashRevision: number
  trashRemainingCount: number
}

type WorkspaceBatch = { files: WorkspaceTrashFile[]; remainingCount: number } & (
  | { operation: 'trash'; id: string; owner: WorkspaceChangeOwner }
  | { operation: 'restore'; receipt: WorkspaceStoredReceipt }
)

export interface WorkspaceChangeStorage {
  checkRevision(): Promise<void>
  receipt(id: string): Promise<WorkspaceStoredReceipt | undefined>
  trash(id: string): Promise<WorkspaceTrashFile[]>
  commit(batch: WorkspaceBatch, reconcile: (receipt: WorkspaceStoredReceipt) => void | Promise<void>): Promise<{
    receipt: WorkspaceStoredReceipt
    reconciled: boolean
  }>
}

export interface WorkspacePersistence {
  readonly blocked: boolean
  readonly workspaceId: string | null
  readonly revision: string
  readonly needsReload: boolean
  save(force?: boolean): Promise<void>
  /** Read committed bytes from IndexedDB, never the live WASM filesystem. */
  readPersistedFile(path: string): Promise<Uint8Array<ArrayBuffer> | null>
  withChangeStorage<T>(task: (storage: WorkspaceChangeStorage) => Promise<T>): Promise<T>
}

interface WorkspaceState {
  state: 'loading' | 'ready' | 'saving' | 'error' | 'readonly'
  error: string | null
}

export const useWorkspacePersistence = create<WorkspaceState>(() => ({ state: 'loading', error: null }))
const status = (state: WorkspaceState['state'], error: string | null = null) => useWorkspacePersistence.setState({ state, error })
const FILES = 'files'
const META = 'meta'
const TRASH = 'trash'
const RECEIPTS = 'change_receipts'
const REV = 'revision'
const ID = 'workspace_id'
const DIR = 0o040000, FILE = 0o100000, TYPE = 0o170000

export const workspaceRevision = (revision: number) => `work_rev_${revision}`
export class WorkspaceRevisionConflict extends Error {
  constructor() { super('Workspace changed in another tab. Download any unsaved files before reloading.') }
}

export function workspaceOpaqueId(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(24)), value => value.toString(16).padStart(2, '0')).join('')
}

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open('webvsp-workspace', 2)
    let blocked = false
    request.onupgradeneeded = (event) => {
      const db = request.result
      const meta = event.oldVersion < 1 ? db.createObjectStore(META) : request.transaction!.objectStore(META)
      if (event.oldVersion < 1) db.createObjectStore(FILES, { keyPath: 'path' })
      if (event.oldVersion < 2) {
        db.createObjectStore(TRASH, { keyPath: ['receiptId', 'path'] })
        db.createObjectStore(RECEIPTS, { keyPath: 'id' })
        meta.add(workspaceOpaqueId(), ID)
      }
    }
    request.onerror = () => reject(request.error)
    request.onblocked = () => { blocked = true; reject(new Error('Workspace database is blocked')) }
    request.onsuccess = () => {
      request.result.onversionchange = () => request.result.close()
      if (blocked) request.result.close()
      else resolve(request.result)
    }
  })
}

function restoreEntries(db: IDBDatabase): Promise<{ entries: StoredEntry[]; revision: number; id: string }> {
  return new Promise((resolve, reject) => {
    const tx = db.transaction([FILES, META])
    const entries = tx.objectStore(FILES).getAll()
    const revision = tx.objectStore(META).get(REV)
    const id = tx.objectStore(META).get(ID)
    tx.oncomplete = () => resolve({ entries: entries.result, revision: revision.result ?? 0, id: id.result })
    tx.onabort = () => reject(tx.error ?? new Error('Could not read the workspace'))
  })
}

function readFromStore<T>(db: IDBDatabase, store: string, read: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    const tx = db.transaction(store, 'readonly')
    tx.onabort = () => reject(tx.error ?? new Error('Could not read workspace storage'))
    const req = read(tx.objectStore(store))
    tx.oncomplete = () => resolve(req.result)
  })
}

/** The revision compare and every workspace/receipt/trash write share one IDB
 * transaction. oncomplete, not a request's onsuccess, is the commit point. */
function commit(db: IDBDatabase, expected: number, stores: string[], next: number, write: (tx: IDBTransaction) => void): Promise<void> {
  return new Promise((resolve, reject) => {
    const tx = db.transaction([FILES, META, ...stores], 'readwrite', stores.length ? { durability: 'strict' } : undefined)
    const meta = tx.objectStore(META)
    const check = meta.get(REV)
    let failure: unknown
    tx.onabort = () => reject(failure ?? tx.error ?? new Error('Could not persist workspace'))
    tx.oncomplete = () => resolve()
    check.onsuccess = () => {
      try {
        if ((check.result ?? 0) !== expected) throw new WorkspaceRevisionConflict()
        write(tx)
        if (next !== expected) meta.put(next, REV)
      } catch (error) {
        failure = error
        tx.abort()
      }
    }
  })
}

export function workspaceFileStamp(st: ReturnType<WorkspaceFs['stat']>): string {
  return `${st.mtime.getTime()}:${st.ctime?.getTime()}:${st.size}:${st.ino}:${st.mode}`
}

function list(fs: WorkspaceFs) {
  const entries = new Map<string, { stamp: string; file: boolean; mtime: number }>()
  const dirs = [WORKSPACE_ROOT]
  if (fs.lstat && (fs.lstat(WORKSPACE_ROOT).mode & TYPE) !== DIR) throw new Error('Unsafe workspace root')
  while (dirs.length) {
    const dir = dirs.pop()!
    for (const name of fs.readdir(dir)) {
      if (name === '.' || name === '..') continue
      if (name.includes('/')) throw new Error('Unsafe workspace entry')
      const path = workspacePath(`${dir}/${name}`)
      const st = (fs.lstat ?? fs.stat).call(fs, path)
      const type = st.mode & TYPE
      if (type !== DIR && type !== FILE) continue
      const file = type === FILE
      const mtime = st.mtime.getTime()
      entries.set(path, { stamp: file ? workspaceFileStamp(st) : 'dir', file, mtime })
      if (!file) dirs.push(path)
    }
  }
  return entries
}

function restoreStoredEntry(fs: WorkspaceFs, entry: StoredEntry) {
  // Refuse an existing link/special node in any component before mkdir/write.
  if (fs.lstat) {
    let path = WORKSPACE_ROOT
    const segments = entry.path.slice(WORKSPACE_ROOT.length + 1).split('/')
    if ((fs.lstat(path).mode & TYPE) !== DIR) throw new Error('Unsafe workspace root')
    for (let i = 0; i < segments.length; i++) {
      path += '/' + segments[i]
      try {
        const wanted = entry.bytes !== undefined && i === segments.length - 1 ? FILE : DIR
        if ((fs.lstat(path).mode & TYPE) !== wanted) throw new Error('Unsafe path in stored workspace')
      } catch (error) {
        if ((error as { errno?: number })?.errno !== FS_ERRNO.ENOENT) throw error
        break
      }
    }
  }
  if (entry.bytes === undefined) fs.mkdirTree(entry.path)
  else {
    fs.mkdirTree(entry.path.slice(0, entry.path.lastIndexOf('/')))
    fs.writeFile(entry.path, entry.bytes)
    if (Number.isFinite(entry.mtime)) fs.utime?.(entry.path, entry.mtime, entry.mtime)
  }
}

/** Persist completed writes from the one live WASM filesystem. Ordinary saves
 * and durable changes use the same queue so a checkpoint cannot race a receipt. */
export async function createWorkspacePersistence(fs: WorkspaceFs): Promise<WorkspacePersistence> {
  let db: IDBDatabase | undefined
  let revision = 0
  let identity: string | null = null
  const baseline = new Map<string, { stamp: string }>()
  let conflict = false
  let needsReload = false
  let restoreError: unknown
  const hostWithoutStorage = typeof indexedDB === 'undefined' && typeof window === 'undefined'
  if (!hostWithoutStorage) {
    try {
      db = await openDb()
      const stored = await restoreEntries(db)
      if (typeof stored.id !== 'string' || !stored.id) throw new Error('Workspace database has no identity')
      revision = stored.revision
      for (const entry of stored.entries) workspacePath(entry.path)
      for (const entry of stored.entries) restoreStoredEntry(fs, entry)
      for (const [path, entry] of list(fs)) baseline.set(path, entry)
      identity = stored.id
      status('ready')
    } catch (error) {
      db?.close()
      db = undefined
      restoreError = error
      status('error', error instanceof Error ? error.message : String(error))
    }
  }
  let queue: Promise<unknown> = Promise.resolve()
  const queued = <T,>(fn: () => Promise<T>): Promise<T> => {
    const task = queue.then(fn)
    queue = task.catch(() => {})
    return task
  }
  const storage = () => {
    if (!db) throw restoreError ?? new Error('Workspace storage unavailable')
    return db
  }
  const writable = () => {
    if (needsReload) throw new Error('Workspace needs to reload before another change.')
    if (conflict) throw new WorkspaceRevisionConflict()
    return storage()
  }
  const reportFailure = (error: unknown) => {
    conflict ||= error instanceof WorkspaceRevisionConflict
    if (!needsReload) status(conflict ? 'readonly' : 'error', error instanceof Error ? error.message : String(error))
  }
  return {
    get blocked() { return (!db && !hostWithoutStorage) || conflict || needsReload },
    get workspaceId() { return identity },
    get revision() { return workspaceRevision(revision) },
    get needsReload() { return needsReload },
    save(force = false) {
      if (hostWithoutStorage) return Promise.resolve()
      return queued(async () => {
        try {
          const db = writable()
          const current = list(fs)
          const deletions = [...baseline.keys()].filter(path => !current.has(path))
          const updates: StoredEntry[] = []
          for (const [path, entry] of current) {
            if (baseline.get(path)?.stamp === entry.stamp && !(force && entry.file)) continue
            updates.push({ path, mtime: entry.mtime, ...(entry.file ? { bytes: new Uint8Array(fs.readFile(path)) } : {}) })
          }
          if (!updates.length && !deletions.length) return
          status('saving')
          await commit(db, revision, [], revision + 1, tx => {
            const files = tx.objectStore(FILES)
            for (const path of deletions) files.delete(path)
            for (const file of updates) files.put(file)
          })
          revision++
          baseline.clear()
          for (const [path, entry] of current) baseline.set(path, entry)
          status('ready')
        } catch (error) {
          reportFailure(error)
          throw error
        }
      })
    },
    async readPersistedFile(path) {
      const key = workspacePath(path)
      return queued(async () => {
        const row = await readFromStore<StoredEntry | undefined>(storage(), FILES, store => store.get(key))
        if (row === undefined || row.bytes === undefined) return null
        if (!(row.bytes instanceof Uint8Array) || row.path !== key) throw new Error('Invalid persisted workspace file record')
        return row.bytes
      })
    },
    withChangeStorage(task) {
      return queued(() => task({
        async checkRevision() {
          try {
            const persisted = await readFromStore(writable(), META, store => store.get(REV))
            if ((persisted ?? 0) !== revision) throw new WorkspaceRevisionConflict()
          } catch (error) { reportFailure(error); throw error }
        },
        receipt: id => readFromStore<WorkspaceStoredReceipt | undefined>(storage(), RECEIPTS, store => store.get(id)),
        async trash(id) {
          const entries = await readFromStore<(WorkspaceTrashFile & { receiptId: string })[]>(storage(), TRASH,
            store => store.getAll(IDBKeyRange.bound([id], [id, []], false, true)))
          return entries.map(({ path, bytes, mtime }) => ({ path, bytes, mtime }))
        },
        async commit(batch, reconcile) {
          const db = writable()
          const { files } = batch
          const next = files.length ? revision + 1 : revision
          const restore = batch.operation === 'restore'
          const directories = new Set<string>()
          for (const { path } of files) {
            if (workspacePath(path) !== path) throw new Error('Invalid stored workspace path')
            let dir = path.slice(0, path.lastIndexOf('/'))
            while (dir !== WORKSPACE_ROOT && !directories.has(dir)) {
              directories.add(dir)
              dir = dir.slice(0, dir.lastIndexOf('/'))
            }
          }
          const receipt: WorkspaceStoredReceipt = restore
            ? { ...batch.receipt, state: 'restored', revision: next, remainingCount: batch.remainingCount }
            : {
              id: batch.id, owner: batch.owner, state: files.length ? 'trashed' : 'no_change',
              fileCount: files.length, paths: files.map(file => file.path), revision: next,
              remainingCount: batch.remainingCount, trashRevision: next, trashRemainingCount: batch.remainingCount,
            }
          status('saving')
          try {
            await commit(db, revision, [TRASH, RECEIPTS], next, tx => {
              const live = tx.objectStore(FILES)
              const trash = tx.objectStore(TRASH)
              const receipts = tx.objectStore(RECEIPTS)
              // The live parents may not be checkpointed yet, or may have been
              // removed after trash. Preserve the batch's directory structure.
              for (const path of directories) {
                const directory = live.get(path)
                directory.onsuccess = () => {
                  if (!directory.result) live.add({ path, mtime: 0 })
                  else if (directory.result.bytes !== undefined) tx.abort()
                }
              }
              for (const file of files) {
                if (restore) {
                  live.add(file)
                  trash.delete([receipt.id, file.path])
                } else {
                  trash.add({ ...file, receiptId: receipt.id })
                  live.delete(file.path)
                }
              }
              if (restore) receipts.put(receipt)
              else receipts.add(receipt)
            })
          } catch (error) { reportFailure(error); throw error }
          revision = next
          try {
            await reconcile(receipt)
            for (const { path } of files) {
              if (restore) baseline.set(path, { stamp: workspaceFileStamp(fs.lstat!(path)) })
              else baseline.delete(path)
            }
          } catch {
            // The durable change already committed. Never checkpoint this stale
            // live view over it. Reload reopens the durable snapshot and receipt.
            needsReload = true
            status('readonly', 'A workspace change committed but the live files could not be verified. Download any other unsaved files, then reload.')
            return { receipt, reconciled: false }
          }
          status('ready')
          return { receipt, reconciled: true }
        },
      }))
    },
  }
}
