import { create } from 'zustand'
import type { ModelTree } from '../api/types'
import { engineStatFile, onEngineEvent, restoreModel, snapshotModel, wasmRequest } from '../api/wasmEngine'
import { useStore } from '../store'

/**
 * Autosave of the unsaved model in this browser (IndexedDB, one record). After each change the
 * unsaved model is copied out. A clean model with a workspace file needs no recovery copy.
 * A reload of an empty session puts
 * the copy straight back: the page reopens with the model as it was, with no dialog.
 *
 * Also requests persistent browser storage (navigator.storage.persist) and surfaces
 * QuotaExceededError / storage failure into useAutosaveStatus for Topbar alerting.
 */

const DB = 'webvsp-autosave'
const STORE = 'model'
const KEY = 'current'
/** Quiet time after the last change before a copy is written. */
const DEBOUNCE_MS = 1000

interface Snapshot {
  bytes: Uint8Array<ArrayBuffer>
  /** The model's own name in the engine (its file name, or OpenVSP's default). */
  name: string
  savedAt: number
}

interface AutosaveStatusState {
  quotaExceeded: boolean
  persistentStorage: boolean | null
  error: string | null
  lastSavedAt: number | null
}

export const useAutosaveStatus = create<AutosaveStatusState>(() => ({
  quotaExceeded: false,
  persistentStorage: null,
  error: null,
  lastSavedAt: null,
}))

function isQuotaError(err: unknown): boolean {
  if (!err || typeof err !== 'object') return false
  const name = (err as { name?: string }).name || ''
  const msg = (err as { message?: string }).message || ''
  return /QuotaExceededError|NS_ERROR_DOM_QUOTA_REACHED/i.test(name) || /quota/i.test(msg)
}

// ------------------------------------------------------------------ storage

function openDb(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB, 1)
    req.onupgradeneeded = () => req.result.createObjectStore(STORE)
    req.onsuccess = () => resolve(req.result)
    req.onerror = () => reject(req.error)
  })
}

/** Run one request on the store and close the database after it. */
async function withStore<T>(mode: IDBTransactionMode, run: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await openDb()
  try {
    return await new Promise<T>((resolve, reject) => {
      const tx = db.transaction(STORE, mode)
      const req = run(tx.objectStore(STORE))
      tx.oncomplete = () => resolve(req.result)
      tx.onerror = () => reject(tx.error)
      tx.onabort = () => reject(tx.error)
    })
  } finally {
    db.close()
  }
}

async function readRecord(): Promise<Snapshot | undefined> {
  return withStore<Snapshot | undefined>('readonly', (s) => s.get(KEY))
}

async function writeRecord(record: Snapshot): Promise<void> {
  await withStore('readwrite', (s) => s.put(record, KEY))
}

async function deleteRecord(): Promise<void> {
  await withStore('readwrite', (s) => s.delete(KEY))
}

// ------------------------------------------------------------------ saving

let enabled = false
let started = false
let timer: ReturnType<typeof setTimeout> | undefined
/** Saves run one at a time, in order. */
let queue: Promise<void> = Promise.resolve()

async function save() {
  if (!enabled) return
  const model = (await wasmRequest('GET', '/model')) as ModelTree
  if (!enabled) return
  const path = model.rawFileName
  const onDisk = model.dirty === false && path?.startsWith('/work/') &&
    await engineStatFile(path).catch(() => null)
  if (!model.geoms.length || onDisk) {
    if (await readRecord()) await deleteRecord()
    useAutosaveStatus.setState({ quotaExceeded: false, error: null, lastSavedAt: null })
    return
  }
  const snap = await snapshotModel()
  if (!enabled) return
  const now = Date.now()
  await writeRecord({ bytes: snap.bytes, name: snap.name, savedAt: now })
  useAutosaveStatus.setState({ quotaExceeded: false, error: null, lastSavedAt: now })
}

function handleSaveError(err: unknown) {
  console.warn('WebVSP: autosave failed', err)
  const msg = err instanceof Error ? err.message : String(err)
  useAutosaveStatus.setState({
    quotaExceeded: isQuotaError(err),
    error: msg,
  })
}

function requestSave() {
  if (!enabled) return
  if (timer !== undefined) clearTimeout(timer)
  timer = setTimeout(() => {
    timer = undefined
    queue = queue.then(save).catch(handleSaveError)
  }, DEBOUNCE_MS)
}

/** Flush any debounced autosave immediately (e.g. on page hide / tab switch). */
export function flushAutosaveNow(): Promise<void> {
  if (!enabled) return Promise.resolve()
  if (timer !== undefined) {
    clearTimeout(timer)
    timer = undefined
  }
  queue = queue.then(save).catch(handleSaveError)
  return queue
}

// ------------------------------------------------------------------ startup

/** Begin autosave for this page. Safe to call more than once. */
export function startAutosave() {
  if (started) return
  started = true

  // Request durable browser storage quota so the OS/browser won't silently evict IndexedDB.
  if (typeof navigator !== 'undefined' && navigator.storage?.persist) {
    void navigator.storage
      .persist()
      .then((granted) => useAutosaveStatus.setState({ persistentStorage: granted }))
      .catch(() => {})
  }

  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', () => {
      if (document.visibilityState === 'hidden' && timer !== undefined) {
        void flushAutosaveNow()
      }
    })
  }
  if (typeof window !== 'undefined') {
    window.addEventListener('pagehide', () => {
      if (timer !== undefined) void flushAutosaveNow()
    })
  }

  onEngineEvent((e) => {
    if (e.type === 'model_changed' || e.type === 'saved') requestSave()
  })
  void (async () => {
    // Until the restored model is in place, nothing may be written over the copy.
    try {
      const record = await readRecord()
      const model = (await wasmRequest('GET', '/model')) as { geoms: unknown[] }
      if (record && !model.geoms.length) {
        await restoreModel(record.bytes, record.name)
        await useStore.getState().loadTree()
        useStore.getState().refitAll()
      }
    } catch (err) {
      // A copy that can't be restored leaves an empty session; the page still works.
      console.warn('WebVSP: could not restore the autosaved model', err)
    } finally {
      enabled = true
    }
  })()
}
