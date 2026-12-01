import type { Model, ModelQueries } from './model'
import type { DesignOperation, DesignReadback, DesignSurface } from './types'
import type { DesignBuildState } from './designState'
import type { DesignResolution } from './designResolution'
import type { DesignParameters } from './designParameters'
export async function applyParameterOperation(
  op: Extract<DesignOperation, { kind: 'set_parameter' }>,
  id: string,
  model: ModelQueries,
  state: DesignBuildState,
  resolution: DesignResolution,
  parameters: DesignParameters,
) {
  const { call } = model
  const { ids, readback, geometryNames } = state
  const { locateId, sectionId } = resolution
  const { setParameter, resolveCurrentValue } = parameters
  let station =
    'section' in op && op.section && 'section_index' in op.section ? op.section : undefined
  let sectionResolution: DesignReadback['section_resolution'] = station ? 'explicit' : undefined
  if (op.kind === 'set_parameter') {
    // A model may name a section id as the target, or spell the station as an
    // `XSec_<n>` group. Both mean "this station"; accept them instead of failing.
    const named = op.target && 'geometry_id' in op.target ? String(op.target.geometry_id) : ''
    if (!station && named && !ids.has(named)) {
      const found = await locateId(named)
      if (found?.section) {
        station = found.section
        geometryNames.set(found.geometry, geometryNames.get(found.geometry) ?? '')
      }
    }
    const spelled = op.parameter && 'group' in op.parameter ? String(op.parameter.group ?? '') : ''
    // `XSec_2`, `XSecCurve_2`, `Sym_1` … name a station inside a known group.
    const match = /^(XSec|XSecCurve|WingSect|Section)_(\d+)$/.exec(spelled)
    if (match) {
      const suffixIndex = Number(match[2])
      if (station && (station.surface_index !== 0 || station.section_index !== suffixIndex)) {
        throw new Error(
          `Conflicting section selector: ${spelled} and section ${JSON.stringify(station)}`,
        )
      }
      station ??= { surface_index: 0, section_index: suffixIndex }
      sectionResolution ??= 'group_suffix'
      ;(op.parameter as { group?: string }).group = match[1] === 'XSecCurve' ? 'XSecCurve' : 'XSec'
    }
    // Only one real panel: resolve unscoped panel inputs to station 1. Never
    // pick the first matching parameter or guess a station on a multi-panel wing.
    const panelInput =
      'name' in op.parameter &&
      /^(Taper|Sweep|Sweep_Location|Sec_Sweep|Sec_Sweep_Location|Dihedral|Root_Chord|Tip_Chord|Avg_Chord|Span|Area|Aspect|Twist|Twist_Location)$/.test(
        op.parameter.name,
      )
    const geom = (await call<Model>('model')).geoms.find((item) => item.id === id)
    const wingPanelDriver =
      'name' in op.parameter &&
      /^(Taper|Sweep|Sweep_Location|Sec_Sweep|Sec_Sweep_Location|Dihedral|Root_Chord|Tip_Chord|Avg_Chord|Span|Area|Aspect)$/.test(
        op.parameter.name,
      )
    if (
      geom?.type.toUpperCase() === 'WING' &&
      station?.surface_index === 0 &&
      station.section_index === 0 &&
      wingPanelDriver
    ) {
      // Redirect only the WingGeom panel driver fields. Station 0's root-airfoil
      // data is real; reject other non-curve station fields instead of guessing.
      if ('name' in op.parameter && /^(Twist|Twist_Location)$/.test(op.parameter.name)) {
        throw new Error(
          `${op.parameter.name} is root-section data and station 0 has no physical panel; ` +
            'set twist at the actual tip section (section_index: 1), after checking the root-airfoil station.',
        )
      }
      station = { surface_index: 0, section_index: 1 }
      sectionResolution = 'ghost_panel_redirect'
    }
    if (!station && panelInput && (!spelled || spelled === 'XSec')) {
      if (geom?.type.toUpperCase() === 'WING') {
        const surfaces = await call<DesignSurface[]>('geomXSecs', id)
        if (surfaces.length === 1 && surfaces[0].xsecs.length === 2) {
          station = { surface_index: 0, section_index: 1 }
          sectionResolution = 'single_wing_panel'
        }
      }
    }
  }
  let section = station ? await sectionId(id, station) : undefined
  if (op.kind === 'set_parameter') {
    // Fine tuning: the caller may ask for a relative change. Resolve it here,
    // where the current value is known, and write the absolute result.
    let target = op.value
    if (op.delta !== undefined || op.delta_percent !== undefined) {
      const current = await resolveCurrentValue(section ?? id, !!section, op.parameter, id)
      target =
        op.delta_percent !== undefined
          ? current * (1 + op.delta_percent / 100)
          : current + (op.delta ?? 0)
    }
    let written: Awaited<ReturnType<typeof setParameter>>
    try {
      written = await setParameter(section ?? id, !!section, op.parameter, target, id)
    } catch (error) {
      // A driver written just before can rebuild the section list; update, take a
      // fresh station id and try once more instead of failing the whole build.
      const detail = error instanceof Error ? error.message : String(error)
      if (!section || !station || !/not found in the current model/i.test(detail)) throw error
      await call('liveUpdate')
      const fresh = await sectionId(id, station)
      written = await setParameter(fresh, true, op.parameter, target, id)
      section = fresh
    }
    readback.push({
      kind: op.kind,
      geometry_id: id,
      section_id: section,
      parameters: [...written],
      ...(station
        ? {
            resolved_section: station,
            section_resolution: sectionResolution,
          }
        : {}),
    })
  }
}
