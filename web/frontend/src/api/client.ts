import type { BBox, ModelTree, NativeUndoHistory, ServerEvent, UndoState } from './types'
import { wasmConnect, wasmRequest, WasmEngineError } from './wasmEngine'

class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

/** A request to the engine (OpenVSP in this tab, see wasmEngine.ts). */
async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  try {
    return (await wasmRequest(method, path, body)) as T
  } catch (err) {
    if (err instanceof WasmEngineError) throw new ApiError(err.status, err.message)
    throw err
  }
}

const enc = encodeURIComponent

export const api = {
  model: () => request<ModelTree>('GET', '/model'),
  geomTypes: () => request<string[]>('GET', '/geom-types'),
  addGeom: (type: string, parent?: string) => request<{ id?: string }>('POST', '/geoms', { type, ...(parent ? { parent } : {}) }),
  bbox: () => request<BBox | null>('GET', '/bbox'),
  /** Every geom's bounding box, hidden ones too. */
  bboxAll: () => request<BBox | null>('GET', '/bbox/all'),
  mesh: (id: string) => request<ArrayBuffer>('GET', `/geoms/${enc(id)}/mesh`),
  /** Native geometry parameter IDs, XSec ownership, and metadata reads. */
  geomXSecs: (id: string) => request<Array<{ id: string; xsecs: string[] }>>('GET', `/geoms/${enc(id)}/xsecs`),
  xsecParmIds: (xsecId: string) => request<string[]>('GET', `/xsecs/${enc(xsecId)}/parms`),
  geomParmIds: (id: string) => request<string[]>('GET', `/geoms/${enc(id)}/parms`),
  geomParm: (id: string, parm: string) =>
    request<{ id?: string; name: string; value: number; group: string; groupName?: string; container?: string; active?: boolean }>(
      'GET',
      `/geoms/${enc(id)}/parms/${enc(parm)}`,
    ),
  /** Select a geom as a click in the 3D view does; toggle (a shift click) adds it or takes it out */
  pick: (id: string, toggle = false) => request('POST', '/pick', { id, toggle }),
  /** Route a 3D surface or space click to active Measure / COR / View-Normal / Routing pickers */
  pickPoint: (id: string, point: [number, number, number], surface = true) =>
    request<{ ok: boolean; mode: string }>('POST', '/pick-point', { id, point, surface }),
  /** Atomically select multiple geometries (3D viewport box-select) */
  pickMany: (ids: string[], append = false) => request<{ ok: boolean }>('POST', '/pick-many', { ids, append }),
  /** A geom's origin in the 3D view, and moving geoms by an offset (the move gizmo; one undo) */
  geomOrigin: (id: string) => request<[number, number, number]>('GET', `/geoms/${enc(id)}/origin`),
  moveGeoms: (ids: string[], delta: [number, number, number]) => request('POST', '/geoms/move', { ids, delta }),
  /** Copies geoms in place (each under its original's parent) and selects the copies. */
  duplicateGeoms: (ids: string[]) => request<{ ids: string[] }>('POST', '/geoms/duplicate', { ids }),
  /** Sets geoms' draw type (GEOM_DRAW_WIRE=0, HIDDEN=1, SHADE=2, TEXTURE=3, NONE=4). */
  setDrawType: (ids: string[], type: number) => request('POST', '/geoms/draw-type', { ids, type }),
  /** Rotates each geom about its own origin, about a world axis (degrees). */
  rotateGeoms: (ids: string[], axis: [number, number, number], angle: number) => request('POST', '/geoms/rotate', { ids, axis, angle }),
  /** Native ParmMgr parameter-level undo/redo (preserves modelEpoch, pinned params, and selection). */
  undo: () => request<{ ok: boolean; undo: UndoState }>('POST', '/undo'),
  redo: () => request<{ ok: boolean; undo: UndoState }>('POST', '/redo'),
  history: (limit = 32) => request<NativeUndoHistory>('GET', '/history', { limit }),
  /** Native OpenVSP ResultsMgr queries and WriteResultsCSVFile export. */
  resultsNames: () => request<string[]>('GET', '/results/names'),
  resultsIds: () => request<string[]>('GET', '/results/ids'),
  latestResultId: (name: string) => request<string>('GET', `/results/latest/${enc(name)}`),
  exportResultsCsv: (id: string, path: string) => request('POST', '/results/export-csv', { id, path }),
}

/** Engine messages that aren't model events: GUI mirror output and prompt bookkeeping. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export type SocketMessage = ServerEvent | { type: 'mirror_snapshot' | 'mirror' | 'dialog_done'; [k: string]: any }

/** Model events and the mirrored GUI's output, once OpenVSP has started. */
export const connectEvents = wasmConnect
