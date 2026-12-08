import type { ModelQueries } from './model'
import type {
  DesignInspection,
  DesignParameter,
  DesignParmLink,
  IsolatedDesignInspection,
} from './types'
import { boundGeometrySummary, boundVehicleSummary, inspectGeometrySummary, inspectVehicleSummary, readInspectionSets, type PartSummary, type VehiclePart } from './inspectionSummary'
import { driverPattern } from './utils'

const WING_SOURCE_STATION_PARAMETERS = new Set([
  'Span',
  'ProjectedSpan',
  'Area',
  'Root_Chord',
  'Tip_Chord',
  'Avg_Chord',
  'Taper',
  'Sweep',
  'Dihedral',
  'Twist',
])

export function isWingSourceStationParameter(
  geometryType: string,
  parameter: Pick<DesignParameter, 'name' | 'group' | 'groupName'>,
): boolean {
  return geometryType.toLowerCase() === 'wing'
    && parameter.groupName === 'XSec'
    && parameter.group === 'XSec_0'
    && WING_SOURCE_STATION_PARAMETERS.has(parameter.name)
}

function visibleParameters(
  geometryType: string,
  parameters: DesignParameter[],
  explicitSection: boolean,
): DesignParameter[] {
  if (explicitSection) return parameters
  return parameters.filter(
    (parameter) => !isWingSourceStationParameter(geometryType, parameter),
  )
}

const HEADLINE_TOTAL_PARAMETERS = new Set([
  'TotalSpan',
  'TotalArea',
  'TotalChord',
  'TotalAR',
  'TotalProjectedSpan',
  'TotalLength',
])

const CONTROLLING_PANEL_GROUP = /^XSec_[1-9]\d*$/

function parameterPriority(
  geometryType: string,
  parameter: Pick<DesignParameter, 'name' | 'group' | 'groupName' | 'type' | 'active'>,
): number {
  const isFlag = parameter.type !== 0 || /flag$/i.test(parameter.name)
  if (isFlag || parameter.group === 'EndCap' || parameter.groupName === 'EndCap') return 3
  if (HEADLINE_TOTAL_PARAMETERS.has(parameter.name)) return 0
  if (
    geometryType.toLowerCase() === 'wing'
    && CONTROLLING_PANEL_GROUP.test(parameter.group)
    && WING_SOURCE_STATION_PARAMETERS.has(parameter.name)
  ) {
    return 0
  }
  if (
    parameter.active
    && driverPattern.test(parameter.name)
    && parameter.group !== 'XSec_0'
    && parameter.group !== 'Mass_Props'
  ) {
    return 1
  }
  if (parameter.group === 'XSec_0' || parameter.group === 'Mass_Props') return 2
  return 1
}

export function rankParameters<
  T extends Pick<DesignParameter, 'name' | 'group' | 'groupName' | 'type' | 'active'>,
>(geometryType: string, parameters: T[]): T[] {
  return parameters
    .map((parameter, index) => ({
      parameter,
      index,
      priority: parameterPriority(geometryType, parameter),
    }))
    .sort((a, b) => a.priority - b.priority || a.index - b.index)
    .map((entry) => entry.parameter)
}

export function parameterQueryTerms(query?: string): string[] {
  return [
    ...new Set(
      (query ?? '')
        .split(/[|,\s]+/)
        .map((term) => term.trim().toLowerCase())
        .filter(Boolean),
    ),
  ]
}

export function matchesParameterQuery(
  parameter: Pick<DesignParameter, 'name' | 'group' | 'groupName'>,
  query?: string,
): boolean {
  const terms = parameterQueryTerms(query)
  if (!terms.length) return true
  const haystack = `${parameter.name} ${parameter.group} ${parameter.groupName}`.toLowerCase()
  return terms.some((term) => haystack.includes(term))
}

export function selectInspectionParameters(
  catalogue: DesignParameter[],
  geometryType: string,
  parameterNames?: string[],
  parameterQuery?: string,
  explicitSection = false,
): {
  parameters: DesignParameter[]
  ambiguousParameterNames: string[]
  unmatchedParameterNames: string[]
} {
  const requested = [
    ...new Set((parameterNames ?? []).map((name) => name.trim()).filter(Boolean)),
  ]
  if (!requested.length) {
    const parameters = rankParameters(
      geometryType,
      visibleParameters(
        geometryType,
        catalogue.filter((parameter) => matchesParameterQuery(parameter, parameterQuery)),
        explicitSection,
      ),
    )
    return {
      parameters,
      ambiguousParameterNames: [],
      unmatchedParameterNames: [],
    }
  }

  const byName = new Map<string, DesignParameter[]>()
  for (const parameter of catalogue) {
    const key = parameter.name.toLowerCase()
    byName.set(key, [...(byName.get(key) ?? []), parameter])
  }
  const matching = requested.flatMap(
    (name) => (byName.get(name.toLowerCase()) ?? []).slice(0, 8),
  )
  const visibleExact = visibleParameters(geometryType, matching, explicitSection)
  const selectedNames = new Map<string, number>()
  for (const parameter of visibleExact) {
    const key = parameter.name.toLowerCase()
    selectedNames.set(key, (selectedNames.get(key) ?? 0) + 1)
  }
  const exactIds = new Set(visibleExact.map((parameter) => parameter.id))
  const extra = parameterQueryTerms(parameterQuery).length
    ? visibleParameters(
        geometryType,
        catalogue.filter(
          (parameter) => !exactIds.has(parameter.id)
            && matchesParameterQuery(parameter, parameterQuery),
        ),
        explicitSection,
      )
    : []
  return {
    parameters: [...visibleExact, ...rankParameters(geometryType, extra)],
    ambiguousParameterNames: requested.filter(
      (name) => (selectedNames.get(name.toLowerCase()) ?? 0) > 1,
    ),
    unmatchedParameterNames: requested.filter(
      (name) => !selectedNames.get(name.toLowerCase()),
    ),
  }
}

export function createInspector(model: ModelQueries, snapshotSha256: string) {
  const {
    call,
    getParms,
    getSurfaces,
    parameterIds,
    geometryTreeWithOrigins,
    sweepSettingContainer,
    settingParm,
    sweepConfigKeys,
  } = model
  async function inspect(query: DesignInspection): Promise<IsolatedDesignInspection> {
    if (query.include?.includes('links')) {
      const data = await call<{ total: number; links: DesignParmLink[] }>('parmLinks', String(query.offset), String(query.limit))
      const end = query.offset + query.limit
      return { snapshot_sha256: snapshotSha256, ...data, next_offset: end < data.total ? end : null }
    }
    const { geoms } = await geometryTreeWithOrigins()
    const page = <T>(items: T[]) => items.slice(query.offset, query.offset + query.limit)
    const next = (total: number) =>
      query.offset + query.limit < total ? query.offset + query.limit : null
    const geomIds = geoms.map(geom => geom.id)
    const sets = query.include?.includes('sets') ? await readInspectionSets(model, geomIds, false) : undefined
    let named: ReturnType<typeof readInspectionSets> | undefined
    const namedSets = () => named ??= readInspectionSets(model, geomIds, true)
    const vehicleSummary = () => namedSets().then(sets => inspectVehicleSummary(model, sets))
    const missing: string[] = []
    let analysis_settings: DesignParameter[] | undefined
    if (query.include_analysis_settings) {
      const container = await sweepSettingContainer()
      analysis_settings = await Promise.all(
        sweepConfigKeys.map((key) => settingParm(container, key)),
      )
    }
    if (query.container_id || query.container_name) {
      if (query.container_id && query.container_name) throw new Error('Use one native container selector')
      const id = query.container_id ?? await model.containerId(query.container_name!)
      const containerParms = await model.containerParms(id)
      const names = query.parameter_names?.map(name => name.toLowerCase())
      let rows: DesignParameter[]
      if (names?.length && query.parameter_query) {
        const exact = containerParms.filter(p => names.includes(p.name.toLowerCase()))
        const exactIds = new Set(exact.map(p => p.id))
        const extra = containerParms.filter(
          p => !exactIds.has(p.id) && matchesParameterQuery(p, query.parameter_query),
        )
        rows = [...exact, ...extra]
      } else {
        rows = containerParms.filter(p =>
          (!names || names.includes(p.name.toLowerCase())) &&
          matchesParameterQuery(p, query.parameter_query))
      }
      return { snapshot_sha256: snapshotSha256, container_id: id,
        container_name: query.container_name === 'VSPAEROSettings'
          ? query.container_name : await model.api<string>('GetContainerName', 'S', id),
        parameters: page(rows), analysis_settings, ...(sets ? { sets } : {}), total: rows.length, next_offset: next(rows.length) }
    }
    if (query.geometry_ids?.length) {
      // Keep the existing per-part readback and include the same compact
      // aircraft card as a catalogue read, scoped to the requested part IDs.
      const parts = []
      for (const id of query.geometry_ids.slice(0, 12)) {
        const geom = geoms.find((item) => item.id === id)
        if (!geom) continue
        const geometry: typeof geom & { summary?: PartSummary } = { ...geom }
        let drivers: DesignParameter[] | undefined
        try {
          const rows = await getParms(await parameterIds(geom.id))
          const usable = rows.filter(
            (p) => p.active && p.value !== null && driverPattern.test(p.name)
              && !isWingSourceStationParameter(geom.type, p),
          )
          if (usable.length) drivers = usable.slice(0, 10)
          const { part } = await inspectGeometrySummary(model, geom, rows, false)
          geometry.summary = part
        } catch {
          missing.push(`geometry_summary:${geom.id}`)
        }
        const surfaces = await getSurfaces(geom.id)
        let bbox: { min: number[]; max: number[] } | undefined
        try {
          const [min, max] = await Promise.all([
            call<[number, number, number]>('liveGeomBBoxMin', geom.id, '1', 0),
            call<[number, number, number]>('liveGeomBBoxMax', geom.id, '1', 0),
          ])
          if (Array.isArray(min) && Array.isArray(max)) bbox = { min, max }
        } catch {
          // A missing box is explicit so it cannot be mistaken for a checked placement.
        }
        parts.push({ geometry, surfaces, drivers, ...(bbox ? { bbox } : { bbox_missing: true }) })
      }
      const geometries = parts.map(part => part.geometry)
      const vehicle = await vehicleSummary().catch(() => { missing.push('vehicle_summary') })
      return {
        snapshot_sha256: snapshotSha256,
        parts,
        geometries,
        ...(vehicle ? { vehicle_summary: boundVehicleSummary(vehicle, geometries) } : {}),
        ...(missing.length ? { missing } : {}),
        ...(sets ? { sets } : {}),
        total: parts.length,
        next_offset: null,
      }
    }
    if (!query.geometry_id) {
      // Listing the tree is the moment to answer "what can I set here?": probe each part
      // once and return its strongest drivers, so callers stop hunting names one by one.
      const summaries = new Map<string, PartSummary>()
      const drivers = new Map<string, DesignParameter[]>()
      const boxes = new Map<string, { min: number[]; max: number[] }>()
      const detached = new Set<string>()
      const requestedNames =
        query.parameter_names?.map((name) => name.trim().toLowerCase()).filter(Boolean) ?? []
      for (const geom of page(geoms)) {
        try {
          const rows = await getParms(await parameterIds(geom.id))
          try {
            const { part } = await inspectGeometrySummary(model, geom, rows, false)
            summaries.set(geom.id, part)
          } catch {
            missing.push(`geometry_summary:${geom.id}`)
          }
          const usable = rows.filter(
            (p) => p.active && p.value !== null && driverPattern.test(p.name)
              && !isWingSourceStationParameter(geom.type, p),
          )
          let selected: DesignParameter[] = usable.slice(0, 10)
          if (requestedNames.length) {
            const byName = new Map<string, DesignParameter[]>()
            for (const row of rows) {
              const key = row.name.toLowerCase()
              byName.set(key, [...(byName.get(key) ?? []), row])
            }
            const exact = requestedNames.flatMap((name) => (byName.get(name) ?? []).slice(0, 8))
            selected = [...exact, ...selected.filter((item) => !exact.includes(item))].slice(0, 64)
          }
          if (selected.length) drivers.set(geom.id, selected)
        } catch {
          missing.push(`geometry_summary:${geom.id}`)
        }
        try {
          const [min, max] = await Promise.all([
            call<[number, number, number]>('liveGeomBBoxMin', geom.id, '1', 0),
            call<[number, number, number]>('liveGeomBBoxMax', geom.id, '1', 0),
          ])
          if (Array.isArray(min) && Array.isArray(max)) boxes.set(geom.id, { min, max })
        } catch {
          /* no bbox available for this part */
        }
      }
      // Fetch off-page parent bboxes so detached checks stay accurate across pagination boundaries.
      const geomIdSet = new Set(geoms.map((g) => g.id))
      for (const geom of page(geoms)) {
        if (geom.parent && !boxes.has(geom.parent) && geomIdSet.has(geom.parent)) {
          try {
            const [min, max] = await Promise.all([
              call<[number, number, number]>('liveGeomBBoxMin', geom.parent, '1', 0),
              call<[number, number, number]>('liveGeomBBoxMax', geom.parent, '1', 0),
            ])
            if (Array.isArray(min) && Array.isArray(max)) boxes.set(geom.parent, { min, max })
          } catch {
            /* no parent bbox available */
          }
        }
      }
      // Parts are placed by transform, never welded: a gap means the numbers do not
      // overlap. Flag it so a detached wing or tail is visible without eyeballing.
      for (const geom of page(geoms)) {
        const own = boxes.get(geom.id)
        const parent = geom.parent ? boxes.get(geom.parent) : undefined
        if (!own || !parent) continue
        const overlap = [0, 1, 2].every(
          (axis) => own.min[axis] <= parent.max[axis] && own.max[axis] >= parent.min[axis],
        )
        if (!overlap) detached.add(geom.id)
      }
      const geometries = page(geoms).map(geom => ({
        ...geom,
        ...(drivers.has(geom.id) ? { drivers: drivers.get(geom.id) } : {}),
        ...(detached.has(geom.id) ? { detached: true } : {}),
        summary: summaries.get(geom.id),
      }))
      const vehicle = await vehicleSummary().catch(() => { missing.push('vehicle_summary') })
      return {
        snapshot_sha256: snapshotSha256,
        geometries,
        ...(vehicle ? { vehicle_summary: boundVehicleSummary(vehicle, geometries) } : {}),
        ...(missing.length ? { missing } : {}),
        analysis_settings,
        ...(sets ? { sets } : {}),
        total: geoms.length,
        next_offset: next(geoms.length),
      }
    }
    const geometry = geoms.find((item) => item.id === query.geometry_id)
    if (!geometry) throw new Error('Geometry does not exist in the frozen candidate')
    const surfaces = await getSurfaces(geometry.id)
    const station = query.section
    const section_id = station && surfaces[station.surface_index]?.xsecs[station.section_index]
    if (station && !section_id)
      throw new Error('Cross-section does not exist at those native indices')
    const ids = await parameterIds(geometry.id, section_id)
    const terms = parameterQueryTerms(query.parameter_query)
    let selected: DesignParameter[]
    let total: number
    let ambiguousNames: string[] | undefined
    let unmatchedNames: string[] | undefined
    let broadCatalogue: DesignParameter[] | undefined
    if (query.parameter_names) {
      const catalogue: DesignParameter[] = []
      for (let i = 0; i < ids.length; i += 64)
        catalogue.push(...(await getParms(ids.slice(i, i + 64))))
      const chosen = selectInspectionParameters(
        catalogue,
        geometry.type,
        query.parameter_names,
        query.parameter_query,
        !!station,
      )
      ambiguousNames = chosen.ambiguousParameterNames
      unmatchedNames = chosen.unmatchedParameterNames
      total = chosen.parameters.length
      selected = page(chosen.parameters)
    } else if (terms.length) {
      const matches: DesignParameter[] = []
      for (let i = 0; i < ids.length; i += 64) {
        matches.push(
          ...(await getParms(ids.slice(i, i + 64))).filter((p) =>
            matchesParameterQuery(p, terms.join(' ')),
          ),
        )
      }
      const visible = rankParameters(geometry.type, visibleParameters(geometry.type, matches, !!station))
      total = visible.length
      selected = page(visible)
    } else {
      // No query: return the parameters that are actually usable inputs, not the first
      // page of a few hundred derived values. This is the one call that answers "what
      // can I set on this geometry?" without the caller guessing names.
      const catalogue: DesignParameter[] = []
      for (let i = 0; i < ids.length; i += 64)
        catalogue.push(...(await getParms(ids.slice(i, i + 64))))
      if (!section_id) broadCatalogue = catalogue
      // Additive only: drivers first, then everything else (the previous behaviour),
      // so a geometry whose names the heuristic misses still lists its catalogue.
      const inputs = catalogue.filter(
        (parameter) =>
          parameter.active && parameter.value !== null && driverPattern.test(parameter.name)
          && !isWingSourceStationParameter(geometry.type, parameter),
      )
      const rest = visibleParameters(
        geometry.type,
        catalogue.filter((parameter) => !inputs.includes(parameter)),
        !!station,
      )
      const list = [...inputs, ...rest]
      total = list.length
      selected = page(list)
    }
    const parms = selected
    let bbox: { min: [number, number, number]; max: [number, number, number] } | undefined
    let children: string[] | undefined
    if (query.include?.length) {
      try {
        if (query.include.includes('bbox')) {
          const [min, max] = await Promise.all([
            call<[number, number, number]>('liveGeomBBoxMin', geometry.id, '1', 0),
            call<[number, number, number]>('liveGeomBBoxMax', geometry.id, '1', 0),
          ])
          if (Array.isArray(min) && Array.isArray(max)) bbox = { min, max }
        }
        if (query.include.includes('children')) {
          const value = await call<unknown>('liveGeomChildren', geometry.id)
          if (Array.isArray(value))
            children = value.filter((item): item is string => typeof item === 'string')
        }
      } catch {
        /* optional extras: never fail the catalogue read for them */
      }
    }
    // One inspect should be enough to understand the aircraft: report every part's
    // name, origin and headline totals next to the part that was asked about.
    const fleet = [] as Array<{
      id: string
      name: string
      type: string
      origin?: number[]
      totals?: Record<string, number>
    }>
    for (const item of geoms.slice(0, 24)) {
      const totals: Record<string, number> = {}
      try {
        const rows = await getParms((await parameterIds(item.id)))
        for (const row of rows) {
          if (
            row.value !== null &&
            /^(TotalSpan|TotalArea|TotalLength|TotalChord|TotalAR|TotalProjectedSpan)$/.test(
              row.name,
            )
          ) {
            totals[row.name] = row.value
          }
        }
      } catch {
        /* no catalogue for this part */
      }
      fleet.push({
        id: item.id,
        name: item.name,
        type: item.type,
        ...(item.origin ? { origin: item.origin } : {}),
        ...(Object.keys(totals).length ? { totals } : {}),
      })
    }
    let semantic_summary: IsolatedDesignInspection['semantic_summary']
    if (!query.parameter_names?.length) {
      try {
        const [{ summary }, named] = await Promise.all([
          inspectGeometrySummary(model, geometry, broadCatalogue), namedSets(),
        ])
        summary.sets = named.filter(set => set.geometry_ids.includes(geometry.id)).map(set => set.name)
        semantic_summary = boundGeometrySummary(summary)
      } catch {
        missing.push('semantic_summary')
      }
    }
    const vehicle = query.include?.includes('summary')
      ? await vehicleSummary().catch(() => { missing.push('vehicle_summary') })
      : undefined
    if (vehicle) {
      const parts: VehiclePart[] = []
      for (const geom of page(geoms)) {
        try {
          const { part } = await inspectGeometrySummary(model, geom, geom.id === geometry.id ? broadCatalogue : undefined, false)
          parts.push({ id: geom.id, name: geom.name, summary: part })
        } catch {
          missing.push(`geometry_summary:${geom.id}`)
        }
      }
      boundVehicleSummary(vehicle, parts)
      vehicle.geometries = parts.filter(part => part.summary)
    }
    return {
      snapshot_sha256: snapshotSha256,
      geometry,
      semantic_summary,
      ...(vehicle ? { vehicle_summary: vehicle } : {}),
      ...(missing.length ? { missing } : {}),
      surfaces,
      section_id,
      parameters: parms,
      analysis_settings,
      ...(sets ? { sets } : {}),
      ...(ambiguousNames?.length ? { ambiguous_parameter_names: ambiguousNames } : {}),
      ...(unmatchedNames?.length ? { unmatched_parameter_names: unmatchedNames } : {}),
      ...(bbox ? { bbox } : {}),
      ...(children ? { children } : {}),
      fleet,
      total,
      next_offset: next(total),
    }
  }

  return inspect
}
