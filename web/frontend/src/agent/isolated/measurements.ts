import type { ModelQueries } from './model'

export function createMeasurements(model: ModelQueries) {
  const { call, geometryTree } = model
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

  return { collectGeometryMeshes }
}
