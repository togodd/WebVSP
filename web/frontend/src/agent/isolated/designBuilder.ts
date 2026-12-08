import type { VspModule } from './engineTypes'
import type { Measurements } from './measurements'
import type { Model, ModelQueries } from './model'
import type {
  DesignOperation,
  DesignReadback,
  DesignStation,
  IsolatedDesignResult,
  WorkerRequest,
} from './types'
import { sha256Hex } from '../../lib/crypto'
import { packet } from './utils'
import { createDesignResolution } from './designResolution'
import { createDesignParameters } from './designParameters'
import { applyDesignOperations } from './designOperations'
import { validateDesign } from './designValidation'
async function readAdvLinkOutputs(
  model: ModelQueries,
  geometryNames: Map<string, string>,
): Promise<{
  rows: NonNullable<IsolatedDesignResult['adv_link_readback']>
  count: number
}> {
  const { call, getParm } = model
  try {
    const names = await call<string[]>('liveApi', 'GetAdvLinkNames', 'V0\x1f0;')
    if (!Array.isArray(names) || names.length === 0) return { rows: [], count: 0 }
    const rows: NonNullable<IsolatedDesignResult['adv_link_readback']> = []
    for (let idx = 0; idx < Math.min(names.length, 32); idx++) {
      const idxEnc = `Vi\x1f${packet(idx)}`
      const [outVars, outParms] = await Promise.all([
        call<string[]>('liveApi', 'GetAdvLinkOutputNames', idxEnc),
        call<string[]>('liveApi', 'GetAdvLinkOutputParms', idxEnc),
      ])
      for (let k = 0; k < Math.min(outVars.length, outParms.length); k++) {
        const pid = outParms[k]
        if (!pid) continue
        const info = await getParm(pid).catch(() => null)
        if (!info) continue
        rows.push({
          link: names[idx],
          var: outVars[k],
          parameter_ref: pid,
          container_id: info.container || '',
          container_name: geometryNames.get(info.container || '') || '',
          group: info.group || '',
          name: info.name || outVars[k],
          value: typeof info.value === 'number' && Number.isFinite(info.value) ? info.value : null,
        })
      }
    }
    return { rows, count: names.length }
  } catch {
    return { rows: [], count: 0 }
  }
}

export function createDesignBuilder(
  model: ModelQueries,
  measurements: Measurements,
  fs: VspModule['FS'],
  request: WorkerRequest,
) {
  const { call, geometryTree } = model
  async function build(operations: DesignOperation[]): Promise<IsolatedDesignResult> {
    const refs = new Map<string, string>()
    const ids = new Set((await geometryTree()).geoms.map((geom) => geom.id))
    const types = await call<string[]>('geomTypes')
    const checks: { id: string; name: string; value: number }[] = []
    const airfoilChecks: {
      geometry: string
      section: DesignStation
      shape: number
    }[] = []
    const readback: DesignReadback[] = []
    const geometryNames = new Map<string, string>()
    // Seed from the base model: an edit addresses parts that already exist, and their
    // names must resolve even though no add_geometry operation created them here.
    for (const geom of (await call<Model>('model')).geoms) geometryNames.set(geom.id, geom.name)
    const preAdv = await readAdvLinkOutputs(model, geometryNames)
    const preAdvVals = new Map<string, number>()
    for (const row of preAdv.rows) {
      if (row.parameter_ref && typeof row.value === 'number') preAdvVals.set(row.parameter_ref, row.value)
    }
    const state = { refs, ids, types, checks, airfoilChecks, readback, geometryNames }
    const resolution = createDesignResolution(model, state)
    const parameters = createDesignParameters(model, state, resolution)
    const { unchanged, converted } = parameters
    await applyDesignOperations(operations, model, state, resolution, parameters, fs)
    const { path, drifted, airfoilDrift, display, warnings, planform, totals, configuration_counts } =
      await validateDesign(model, measurements, state, resolution, converted, request)
    const postAdv = await readAdvLinkOutputs(model, geometryNames)
    const adv_link_readback = postAdv.rows.map((row) => {
      const prev = preAdvVals.get(row.parameter_ref)
      return prev !== undefined ? { ...row, previous: prev } : row
    })
    const effectiveCounts =
      configuration_counts ?? (postAdv.count > 0 ? { geoms: ids.size, adv_links: postAdv.count } : undefined)
    const candidate = new Uint8Array(fs.readFile(path))
    if (!candidate.byteLength) throw new Error('OpenVSP produced an empty candidate')
    return {
      bytes: candidate,
      snapshotSha256: await sha256Hex(candidate),
      readback,
      geometryCount: ids.size,
      ...(unchanged.length ? { already_at_value: unchanged } : {}),
      ...(warnings.length ? { warnings: warnings.slice(0, 16) } : {}),
      ...(planform.length ? { planform } : {}),
      ...(totals.length ? { totals } : {}),
      ...(adv_link_readback.length ? { adv_link_readback } : {}),
      ...(effectiveCounts ? { configuration_counts: effectiveCounts } : {}),
      ...(drifted.length ? { changed_after_write: drifted } : {}),
      ...(airfoilDrift.length ? { changed_after_write_airfoil: airfoilDrift } : {}),
      ...(display ? { meshes: display.meshes, geometry_meshes: display.geometry_meshes } : {}),
    }
  }

  return build
}
