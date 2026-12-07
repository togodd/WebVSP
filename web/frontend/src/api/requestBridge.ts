import { WasmEngineError } from './engineTypes'
export function createRequestBridge(
  call: (op: string, a?: string, b?: string, value?: number) => Promise<unknown>,
) {
  const HOME = '/work'

  function displayName(path: string) {
    return path.startsWith(HOME + '/') ? path.slice(HOME.length + 1) : path.replace(/^\//, '')
  }

  /** Same contract as the HTTP request(): JSON results as objects, meshes as ArrayBuffers. */
  async function wasmRequest(method: string, path: string, body?: unknown): Promise<unknown> {
    const b = (body ?? {}) as Record<string, unknown>
    const route = `${method} ${path.split('?')[0]}`
    let m: RegExpMatchArray | null

    if (route === 'GET /model') {
      const tree = (await call('model')) as { fileName: string }
      // A model never saved has OpenVSP's bare default name: no file name at all. A file the user
      // opened or saved is in HOME, so one actually called Unnamed.vsp3 still shows.
      return {
        ...tree,
        rawFileName: tree.fileName,
        fileName: tree.fileName === 'Unnamed.vsp3' ? '' : displayName(tree.fileName),
      }
    }
    if ((m = route.match(/^GET \/geoms\/([^/]+)\/fuselage-length$/)))
      return call('fuselageLength', decodeURIComponent(m[1]))
    if ((m = route.match(/^GET \/geoms\/([^/]+)\/xsecs$/)))
      return call('geomXSecs', decodeURIComponent(m[1]))
    if ((m = route.match(/^GET \/(geoms|xsecs)\/([^/]+)\/parms(?:\/([^/]+))?$/))) {
      const owner = decodeURIComponent(m[2])
      const isXSec = m[1] === 'xsecs'
      return call(
        m[3] ? (isXSec ? 'xsecParm' : 'geomParm') : isXSec ? 'xsecParmIDs' : 'geomParmIDs',
        owner,
        m[3] ? decodeURIComponent(m[3]) : '',
      )
    }
    if ((m = route.match(/^PUT \/(geoms|xsecs)\/([^/]+)\/parms\/([^/]+)$/))) {
      if (typeof b.value !== 'number' || !Number.isFinite(b.value))
        throw new WasmEngineError(400, 'Parameter value must be finite', 'not_written')
      return call(
        m[1] === 'geoms' ? 'geomSetParm' : 'xsecSetParm',
        decodeURIComponent(m[2]),
        decodeURIComponent(m[3]),
        b.value,
      )
    }
    if (route === 'GET /geom-types') return call('geomTypes')
    if (route === 'GET /bbox') return call('bbox')
    if (route === 'GET /bbox/all') return call('bbox', 'all')
    if ((m = route.match(/^GET \/geoms\/([^/]+)\/mesh$/)))
      return call('mesh', decodeURIComponent(m[1]))
    if (route === 'POST /geoms')
      return call('addGeom', String(b.type), b.parent ? String(b.parent) : '')
    if (route === 'POST /geoms/delete') return call('deleteGeoms', (b.ids as string[]).join(','))
    if ((m = route.match(/^PUT \/parms\/([^/]+)$/)))
      return call('setParm', decodeURIComponent(m[1]), '', Number(b.value))
    if (route === 'POST /undo') return call('undo')
    if (route === 'POST /redo') return call('redo')
    if (route === 'GET /history') return call('undoHistory', '', '', Number(b.limit ?? 32))
    if (route === 'GET /results/names') return call('liveResultsNames')
    if (route === 'GET /results/ids') return call('liveResultsIds')
    if ((m = route.match(/^GET \/results\/latest\/([^/]+)$/)))
      return call('liveFindLatestResultsId', decodeURIComponent(m[1]))
    if (route === 'POST /results/export-csv') {
      const resId = String(b.id ?? '')
      const outPath = String(b.path ?? '')
      if (!resId || !outPath) {
        throw new WasmEngineError(400, 'Expected non-empty result id and output path', 'not_written')
      }
      const enc = new TextEncoder()
      const items = [resId, outPath]
      const packet = `${items.length};` + items.map((v) => `${enc.encode(v).length}:${v}`).join('')
      return call('liveApi', 'WriteResultsCSVFile', `ss\x1f${packet}`, 0)
    }
    if (route === 'POST /file/new') return call('newModel')
    if (route === 'POST /pick') return call('pick', String(b.id ?? ''), b.toggle ? '1' : '')
    if (route === 'POST /pick-point') {
      const pt = Array.isArray(b.point) ? (b.point as number[]) : [0, 0, 0]
      const surf = b.surface === false ? 0 : 1
      return call('pickPoint', String(b.id ?? ''), `${pt[0] ?? 0},${pt[1] ?? 0},${pt[2] ?? 0},${surf}`)
    }
    if (route === 'POST /pick-many') {
      const ids = Array.isArray(b.ids) ? (b.ids as string[]).join(',') : ''
      return call('pickMany', ids, b.append ? '1' : '')
    }
    if ((m = route.match(/^GET \/geoms\/([^/]+)\/origin$/)))
      return call('origin', decodeURIComponent(m[1]))
    if (route === 'POST /geoms/move')
      return call('move', (b.ids as string[]).join(','), (b.delta as number[]).join(','))
    if (route === 'POST /geoms/duplicate') return call('duplicate', (b.ids as string[]).join(','))
    if (route === 'POST /geoms/draw-type')
      return call('drawType', (b.ids as string[]).join(','), '', Number(b.type))
    if (route === 'POST /geoms/rotate')
      return call(
        'rotate',
        (b.ids as string[]).join(','),
        (b.axis as number[]).join(','),
        Number(b.angle),
      )
    throw new WasmEngineError(501, `Not available in the in-browser engine: ${method} ${path}`)
  }

  return wasmRequest
}
