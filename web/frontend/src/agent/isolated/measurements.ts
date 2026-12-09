import { measureWingPlanform as measureWing } from '../wingPlanform'
import type { ModelQueries } from './model'
import type { IsolatedDesignResult } from './types'
import { finite } from './utils'
export function createMeasurements(model: ModelQueries) {
  const { call, geometryTree, getSurfaces } = model
  async function collectGeometryMeshes(allowEmpty = false) {
    const { geoms } = await geometryTree()
    if (geoms.length > 64) throw new Error('Candidate preview supports at most 64 geometries')
    // Read user Set membership once for exclude_geoms / highlight_geoms (e.g. "Packaging") parity.
    const setMap = new Map<string, string[]>()
    try {
      const nSets = await call<number>('liveNumSets')
      for (let s = 3; s < nSets; s++) {
        const sname = (await call<string>('liveSetName', '', '', s) || '').trim()
        if (!sname) continue
        const members = await call<string[]>('liveGeomSetAtIndex', '', '', s)
        for (const gid of members) {
          const list = setMap.get(gid)
          if (list) list.push(sname)
          else setMap.set(gid, [sname])
        }
      }
    } catch {
      /* optional set metadata: never block preview */
    }
    const meshes: ArrayBuffer[] = []
    const geometry_meshes: import('./types').IsolatedGeometryMesh[] = []
    let size = 0
    for (const geom of geoms) {
      const mesh = await call<Uint8Array<ArrayBuffer>>('mesh', geom.id)
      const surfaces = new DataView(mesh.buffer, mesh.byteOffset, mesh.byteLength).getUint32(
        4,
        true,
      )
      if (!surfaces) continue
      size += mesh.byteLength
      if (size > 16 * 1024 * 1024)
        throw new Error('Native tessellation exceeds the 16 MiB candidate preview limit')
      meshes.push(
        mesh.byteOffset === 0 && mesh.byteLength === mesh.buffer.byteLength
          ? mesh.buffer
          : mesh.slice().buffer,
      )
      let is_negative = false
      let has_mixed_polarity = false
      try {
        const nMain = await call<number>('liveNumMainSurfs', geom.id)
        if (nMain > 0) {
          const cfdTypes: number[] = []
          for (let s = 0; s < nMain; s++) {
            cfdTypes.push(await model.api<number>('GetGeomVSPSurfCfdType', 'Ii', geom.id, s))
          }
          // APIDefines.h: CFD_NORMAL = 0, CFD_NEGATIVE = 1, CFD_TRANSPARENT = 2
          const allNeg = cfdTypes.every((t) => t === 1)
          const anyNeg = cfdTypes.some((t) => t === 1)
          is_negative = allNeg
          has_mixed_polarity = anyNeg && !allNeg
        }
      } catch {
        /* optional polarity readback */
      }
      geometry_meshes.push({
        geom_id: geom.id,
        name: geom.name,
        type: geom.type,
        mesh_index: meshes.length - 1,
        parent_id: geom.parent || undefined,
        sets: setMap.get(geom.id) ?? [],
        is_negative,
        has_mixed_polarity,
      })
    }
    if (!allowEmpty && !meshes.length) throw new Error('The candidate contains no previewable native surfaces')
    return { meshes, geometry_meshes }
  }

  async function collectMeshes(allowEmpty = false): Promise<ArrayBuffer[]> {
    return (await collectGeometryMeshes(allowEmpty)).meshes
  }

  /** Cross-section and cap parameters identify U rows; chord/sweep come from the mesh. */
  async function measurePlanform(): Promise<NonNullable<IsolatedDesignResult['planform']>> {
    const { geoms } = await geometryTree()
    const measured: NonNullable<IsolatedDesignResult['planform']> = []
    const parmValue = async (owner: string, group: string, name: string) => {
      const id = await call<string>('liveParmFind', owner, `${group}\x1f${name}`)
      if (!id) throw new Error(`Missing tessellation parameter ${name}`)
      return call<number>('liveParmValueById', id)
    }
    for (const geom of geoms) {
      if (geom.type.toUpperCase() !== 'WING') continue
      try {
        const [surfaces, mesh, rootCap, tipCap, capRows] = await Promise.all([
          getSurfaces(geom.id),
          call<Uint8Array<ArrayBuffer>>('mesh', geom.id),
          parmValue(geom.id, 'EndCap', 'CapUMinOption'),
          parmValue(geom.id, 'EndCap', 'CapUMaxOption'),
          parmValue(geom.id, 'EndCap', 'CapUMinTess'),
        ])
        if (surfaces.length !== 1) continue
        const rows = await Promise.all(
          surfaces[0].xsecs.slice(1).map((id) => parmValue(id, 'XSec', 'SectTess_U')),
        )
        const planform = measureWing(mesh, rows, rootCap ? capRows : 0, tipCap ? capRows : 0)
        if (planform) measured.push({ id: geom.id, name: geom.name, ...planform })
        if (measured.length === 24) break // bounded browser receipt
      } catch {
        /* optional readback: one unmeasurable wing must not hide the others */
      }
    }
    return measured
  }

  async function measureTotals(): Promise<NonNullable<IsolatedDesignResult['totals']>> {
    const { geoms } = await geometryTree()
    const measured: NonNullable<IsolatedDesignResult['totals']> = []
    for (const geom of geoms) {
      if (geom.type.toUpperCase() !== 'WING') continue
      const totals: Record<string, number> = {}
      for (const name of [
        'TotalSpan',
        'TotalProjectedSpan',
        'TotalArea',
        'TotalChord',
        'TotalAR',
      ]) {
        try {
          const id = await call<string>('liveParmFind', geom.id, `WingGeom\x1f${name}`)
          if (id) {
            const value = await call<number>('liveParmValueById', id)
            if (finite(value)) totals[name] = value
          }
        } catch {
          /* one unreadable total must not hide the others */
        }
      }
      if (Object.keys(totals).length) measured.push({ id: geom.id, name: geom.name, totals })
      if (measured.length === 24) break
    }
    return measured
  }

  return { collectMeshes, collectGeometryMeshes, measurePlanform, measureTotals }
}
export type Measurements = ReturnType<typeof createMeasurements>
