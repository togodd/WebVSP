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
import { sha256 } from './utils'
import { createDesignResolution } from './designResolution'
import { createDesignParameters } from './designParameters'
import { applyDesignOperations } from './designOperations'
import { validateDesign } from './designValidation'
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
    const state = { refs, ids, types, checks, airfoilChecks, readback, geometryNames }
    const resolution = createDesignResolution(model, state)
    const parameters = createDesignParameters(model, state, resolution)
    const { unchanged, converted } = parameters
    await applyDesignOperations(operations, model, state, resolution, parameters, fs)
    const { path, drifted, airfoilDrift, display, warnings, planform, totals } =
      await validateDesign(model, measurements, state, resolution, converted, request)
    const candidate = new Uint8Array(fs.readFile(path))
    if (!candidate.byteLength) throw new Error('OpenVSP produced an empty candidate')
    return {
      bytes: candidate,
      snapshotSha256: await sha256(candidate),
      readback,
      geometryCount: ids.size,
      ...(unchanged.length ? { already_at_value: unchanged } : {}),
      ...(warnings.length ? { warnings: warnings.slice(0, 16) } : {}),
      ...(planform.length ? { planform } : {}),
      ...(totals.length ? { totals } : {}),
      ...(drifted.length ? { changed_after_write: drifted } : {}),
      ...(airfoilDrift.length ? { changed_after_write_airfoil: airfoilDrift } : {}),
      ...(display ? { meshes: display.meshes, geometry_meshes: display.geometry_meshes } : {}),
    }
  }

  return build
}
