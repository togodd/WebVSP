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
import { createDesignResolution } from './designResolution'
import { createDesignParameters } from './designParameters'
import { applyDesignOperations } from './designOperations'
import { validateDesign } from './designValidation'
import { createModelQueries } from './model'
import { createAdvLinkReadback } from './advLinkReadback'

const parameterOperations = new Set(['set_parameter', 'set_container_parameter'])
const observedNativeWrites = new Set(['geomSetParm', 'xsecSetParm', 'liveParmSetUpdate', 'liveUpdate'])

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
    const links = await createAdvLinkReadback(call)
    const parameterEdits = operations.every(op => parameterOperations.has(op.kind))
    const observedModel = parameterEdits
      ? createModelQueries((op, a, b, value) => observedNativeWrites.has(op)
        ? links.observe(op, a, b, value) : call(op, a, b, value))
      : model
    const state = { refs, ids, types, checks, airfoilChecks, readback, geometryNames }
    const resolution = createDesignResolution(observedModel, state)
    const parameters = createDesignParameters(observedModel, state, resolution)
    const { unchanged, converted } = parameters
    await applyDesignOperations(operations, observedModel, state, resolution, parameters, fs)
    const { path, drifted, airfoilDrift, display, warnings, planform, totals, configuration_counts } =
      await validateDesign(model, measurements, state, resolution, converted, request)
    const linksResult = await links.finish([...(geometryNames.entries())].map(([id, name]) => ({ id, name })))
    const adv_link_readback = linksResult.rows.filter(row => row.link && row.source !== 'direct').map(row => ({
      link: row.link!, var: row.parm, parameter_ref: row.parm_id, container_id: row.geom_id,
      container_name: row.geom_name, group: row.group, name: row.parm,
      previous: row.old, value: row.val, source: row.source === 'link_cascade' ? 'link_cascade' as const : 'unknown' as const,
    }))
    const effectiveCounts = configuration_counts ?? (linksResult.adv_link_count !== null
      ? { geoms: ids.size, adv_links: linksResult.adv_link_count } : undefined)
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
