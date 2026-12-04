import type { ModelQueries } from './model'
import type { DesignBuildState } from './designState'
import type { DesignResolution } from './designResolution'
import type { DesignOperation } from './types'
import { finite, near } from './utils'

type Advanced = Extract<DesignOperation, { kind: 'set_driver_group' | 'rescale_wing' | 'add_geometry_analysis' | 'add_fea_struct' | 'add_fea_part' | 'configure_actuator_disk' }>
const kinds = new Set(['set_driver_group', 'rescale_wing', 'add_geometry_analysis', 'add_fea_struct', 'add_fea_part', 'configure_actuator_disk'])
export const isAdvancedOperation = (op: DesignOperation): op is Advanced => kinds.has(op.kind)

export async function applyAdvancedOperation(op: Advanced, model: ModelQueries, state: DesignBuildState, resolution: DesignResolution) {
  const { api, call } = model
  if (op.kind === 'add_geometry_analysis') {
    const primary = resolution.targetId(op.primary), secondary = resolution.targetId(op.secondary)
    if (primary === secondary) throw new Error('Geometry analysis requires distinct primary and secondary geometry')
    const id = await api<string>('AddGeometryAnalysis', 'S0')
    await api('SetGeometryAnalysisPrimaryGeomID', 'ss', id, primary)
    await api('SetGeometryAnalysisSecondaryGeomID', 'ss', id, secondary)
    if (!id || await api('GetGeometryAnalysisPrimaryGeomID', 'S', id) !== primary || await api('GetGeometryAnalysisSecondaryGeomID', 'S', id) !== secondary) throw new Error('Native geometry analysis readback mismatch')
    state.readback.push({ kind: op.kind, details: { analysis_id: id, primary, secondary } })
    return
  }
  const id = resolution.targetId(op.target)
  let details: Record<string, unknown>
  if (op.kind === 'set_driver_group') {
    if (op.drivers.length !== 3 || new Set(op.drivers).size !== 3 || op.drivers.some(value => !Number.isInteger(value) || value < 0 || value > 7)) throw new Error('Three distinct native wing drivers are required')
    const sections = await model.getSurfaces(id)
    if (op.section_index < 1 || op.section_index >= (sections[0]?.xsecs.length ?? 0)) throw new Error('Unknown wing panel index')
    const previous = await api<number[]>('GetDriverGroup', 'siVint', id, op.section_index)
    await api('SetDriverGroup', 'siiii', id, op.section_index, ...op.drivers)
    await call('liveUpdate')
    const actual = await api<number[]>('GetDriverGroup', 'siVint', id, op.section_index)
    if (actual.length !== 3 || actual.some((value, i) => value !== op.drivers[i])) throw new Error('Native driver combination is invalid or was recomputed')
    details = { section_index: op.section_index, drivers: actual, previous_drivers: previous }
  } else if (op.kind === 'rescale_wing') {
    const rows = await model.containerParms(id)
    const parm = (name: string) => {
      const matches = rows.filter(row => row.name === name)
      if (matches.length !== 1 || !matches[0].value || !finite(matches[0].value)) throw new Error(`Missing unique native wing dimension ${name}`)
      return matches[0]
    }
    const span = parm('TotalProjectedSpan'), area = parm('TotalArea'), chord = parm('TotalChord')
    const wantedArea = op.area ?? area.value!
    if (!finite(op.projected_span) || op.projected_span <= 0 || !finite(wantedArea) || wantedArea <= 0) throw new Error('Positive native wing dimensions are required')
    // An area-only rescale must not rewrite an unchanged span driver: doing so
    // can recompute panel chords before the requested TotalChord update.
    if (!near(span.value!, op.projected_span, 1e-9)) await call('liveParmSetUpdate', span.id, '', op.projected_span)
    const [afterSpanArea, afterSpanChord] = await model.getParms([area.id, chord.id])
    if (!afterSpanArea?.value || !afterSpanChord?.value) throw new Error('Native wing rescale produced invalid dimensions')
    const targetChord = afterSpanChord.value * wantedArea / afterSpanArea.value
    await call('liveParmSetUpdate', chord.id, '', targetChord)
    const [actualSpan, actualArea, actualChord] = await model.getParms([span.id, area.id, chord.id])
    const tolerance = (target: number) => 1e-5 * Math.max(1, Math.abs(target))
    if (!finite(actualSpan.value) || !finite(actualArea.value) || !finite(actualChord.value) ||
        !near(actualSpan.value, op.projected_span, tolerance(op.projected_span)) ||
        !near(actualArea.value, wantedArea, tolerance(wantedArea)) || actualChord.value <= 0) {
      throw new Error('Native wing span/area preservation failed')
    }
    state.checks.push({ id: span.id, name: 'TotalProjectedSpan', value: actualSpan.value })
    state.checks.push({ id: area.id, name: 'TotalArea', value: actualArea.value })
    state.checks.push({ id: chord.id, name: 'TotalChord', value: actualChord.value })
    details = { previous_projected_span: span.value, previous_area: area.value, previous_total_chord: chord.value,
      projected_span: actualSpan.value, area: actualArea.value, total_chord: actualChord.value }
  } else if (op.kind === 'add_fea_struct') {
    const surfaceCount = await call<number>('liveNumMainSurfs', id)
    if (op.surface_index >= surfaceCount) throw new Error('Unknown native FEA surface')
    const index = await api<number>('AddFeaStruct', 'sbi', id, op.skin ? 1 : 0, op.surface_index)
    const structId = await api<string>('GetFeaStructID', 'Si', id, index)
    if (!structId || await api('GetFeaStructParentGeomID', 'S', structId) !== id) throw new Error('Native FEA structure readback mismatch')
    const parts = await api<string[]>('GetFeaPartIDVec', 'Vs', structId)
    let hasSkin = false
    for (const part of parts) if (await api<number>('GetFeaPartType', 'I', part) === 7) hasSkin = true
    if (hasSkin !== op.skin) throw new Error('Native FEA skin readback differs')
    details = { structure_index: index, structure_id: structId, requested_surface_index: op.surface_index, skin: hasSkin }
  } else if (op.kind === 'add_fea_part') {
    const structId = await api<string>('GetFeaStructID', 'Si', id, op.structure_index)
    if (!structId) throw new Error('Unknown native FEA structure')
    const partId = await api<string>('AddFeaPart', 'siiS', id, op.structure_index, op.part_type)
    const parts = await api<string[]>('GetFeaPartIDVec', 'Vs', structId)
    if (!partId || !parts.includes(partId) || await api<number>('GetFeaPartType', 'I', partId) !== op.part_type) throw new Error('Native FEA part readback mismatch')
    details = { structure_index: op.structure_index, structure_id: structId, part_id: partId, part_type: op.part_type }
  } else {
    const rows = await model.containerParms(id)
    const mode = rows.filter(row => row.name === 'PropMode')
    const diameter = rows.filter(row => row.name === 'Diameter')
    if (mode.length !== 1 || diameter.length !== 1) throw new Error('Actuator disks require a native PROP geometry')
    await call('liveParmSetUpdate', mode[0].id, '', 2)
    await call('liveParmSetUpdate', diameter[0].id, '', op.diameter)
    await call('liveUpdate')
    const diskId = await api<string>('FindActuatorDiskByGeom', 'Si', id, 0)
    if (!diskId) throw new Error('Native actuator disk was not created')
    const diskParms = await model.containerParms(diskId)
    const actual: Record<string, number> = {}
    for (const [name, value] of Object.entries({ RotorDiameter: op.diameter, RotorRPM: op.rpm, RotorCT: op.ct, RotorCP: op.cp })) {
      const matches = diskParms.filter(row => row.name === name)
      if (matches.length !== 1 || !finite(value)) throw new Error(`Missing native actuator parameter ${name}`)
      const read = await call<number>('liveParmSetUpdate', matches[0].id, '', value)
      if (!near(read, value, 1e-9)) throw new Error(`Actuator parameter ${name} was clamped`)
      actual[name] = read
    }
    details = { disk_id: diskId, ...actual }
  }
  state.readback.push({ kind: op.kind, geometry_id: id, details })
}
