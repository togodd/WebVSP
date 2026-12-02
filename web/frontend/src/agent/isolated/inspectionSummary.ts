import type { ModelQueries } from './model'
import type { DesignParameter } from './types'
import { encoder, finite } from './utils'

const wingDimensions = ['TotalProjectedSpan', 'TotalArea', 'TotalChord', 'TotalAR']
const wingDrivers = ['Span', 'Area', 'Root_Chord', 'Tip_Chord', 'Taper', 'Sweep',
  'Sweep_Location', 'Dihedral', 'Twist']
const massKeys = ['PointMass', 'Mass_Area', 'Density']
const vspaeroKeys = ['GeomSet', 'ThinGeomSet', 'Sref', 'bref', 'cref', 'RefFlag',
  'MachStart', 'ReCref', 'Vinf', 'Rho', 'WakeNumIter']

const number = (value: number) => Number(value.toPrecision(10))
const bytes = (value: unknown) => encoder.encode(JSON.stringify(value)).length

function values(rows: DesignParameter[], names: string[], group?: string) {
  return Object.fromEntries(rows.flatMap(row =>
    names.includes(row.name) && (!group || row.group === group) && finite(row.value)
      ? [[row.name, number(row.value)]] : [],
  ))
}

export interface GeometrySummary {
  type: string
  dimensions: Record<string, number>
  mass_properties: Record<string, number>
  drivers?: Record<string, Record<string, number>>
  airfoils?: Array<{ surface: number; station: number; shape: number; naca4?: string; CamberInputFlag?: number; Camber?: number; CamberLoc?: number; ThickChord?: number }>
  subsurfaces?: Array<{ id: string; name: string; type: number; range: Record<string, number> }>
  sets?: string[]
  truncated?: boolean
}

export interface PartSummary {
  type: string
  dimensions: Record<string, number>
  airfoil_brief?: GeometrySummary['airfoils']
  control_count: number
  stored_mass_kg?: number
}

export type VehiclePart = { id: string; name: string; summary?: PartSummary }

type NamedSet = { index: number; name: string; geometry_ids: string[] }

export interface VehicleSummary {
  named_sets: NamedSet[]
  control_groups: Array<{ id: string; name: string; ActiveFlag?: number; gains: Record<string, number> }>
  vspaero_brief: Record<string, number>
  mass_scope: string
  geometries?: VehiclePart[]
  truncated?: boolean
}

export async function readInspectionSets(model: ModelQueries, geomIds: string[], namedOnly: boolean): Promise<NamedSet[]> {
  const count = await model.call<number>('liveNumSets')
  if (!Number.isInteger(count) || count < 0) throw new Error('Invalid native geometry set count')
  const geometryIds = new Set(geomIds)
  const first = namedOnly ? 3 : 0 // SET_FIRST_USER
  const sets = await Promise.all(Array.from({ length: Math.max(0, Math.min(64, count) - first) }, async (_, offset) => {
    const index = first + offset
    const [name, members] = await Promise.all([
      model.call<string>('liveSetName', '', '', index),
      model.call<string[]>('liveGeomSetAtIndex', '', '', index),
    ])
    return { index, name, geometry_ids: members.filter(id => geometryIds.has(id)) }
  }))
  return namedOnly ? sets.filter(set => set.geometry_ids.length || set.name !== `Set_${set.index - 3}`) : sets
}

export async function inspectGeometrySummary(model: ModelQueries, geometry: { id: string; type: string },
  catalogue?: DesignParameter[], detailed = true) {
  const type = geometry.type.toUpperCase()
  const { id } = geometry
  const [rows, subs] = await Promise.all([
    catalogue ?? model.parameterIds(id).then(model.getParms),
    model.call<string[]>('liveSubSurfs', id),
  ])
  const summary: GeometrySummary = {
    type, dimensions: {}, mass_properties: values(rows, massKeys, 'Mass_Props'),
  }
  if (type === 'PROP') {
    summary.dimensions = {
      ...values(rows, ['Diameter', 'NumBlade'], 'Design'),
      ...values(rows, ['X_Rel_Rotation', 'Y_Rel_Rotation', 'Z_Rel_Rotation'], 'XForm'),
    }
  }
  if (type === 'WING' || type === 'FUSELAGE') {
    // geomXSecs returns the native station IDs in order. Cap the number of native
    // jobs even for imported models with very large XSec catalogues.
    const surfaces = await model.getSurfaces(id)
    const stations = surfaces.flatMap((surface, index) => surface.xsecs.map((id, station) => ({ id, station, surface: index })))
    const selected = stations.slice(0, 32)
    if (selected.length < stations.length) summary.truncated = true
    if (type === 'WING') {
      summary.dimensions = values(rows, wingDimensions, 'WingGeom')
      if (detailed) {
        const groups = new Map<string, DesignParameter[]>()
        for (const row of rows) {
          if (!row.active || !/^XSec_[1-9]\d*$/.test(row.group) || !wingDrivers.includes(row.name) || !finite(row.value)) continue
          const group = groups.get(row.group) ?? []
          group.push(row)
          groups.set(row.group, group)
        }
        summary.drivers = Object.fromEntries([...groups].map(([group, params]) => [group, values(params, wingDrivers)]))
      }
      summary.airfoils = await Promise.all((detailed ? selected : selected.slice(0, 2)).map(async ({ id, surface, station }) => {
        const [shape, parms] = await Promise.all([
          model.call<number>('liveXSecShape', id),
          model.parameterIds(geometry.id, id).then(model.getParms),
        ])
        const profile = values(parms, ['Camber', 'CamberLoc', 'ThickChord', 'CamberInputFlag'])
        const digits = [profile.Camber * 100, profile.CamberLoc * 10, profile.ThickChord * 100]
        const [camber, position, thickness] = digits.map(Math.round)
        // XS_FOUR_SERIES. Label a native profile only when the readback lands on
        // exact NACA-4 increments. Symmetric profiles have no camber position.
        const exact = digits.every((value, index) => Math.abs(value - Math.round(value)) <= 1e-7 || index === 1 && camber === 0)
        const naca4 = shape === 7 && exact && camber >= 0 && camber <= 9 &&
          (camber === 0 || position >= 1 && position <= 9) && thickness >= 1 && thickness <= 99
          ? `${camber}${camber === 0 ? 0 : position}${String(thickness).padStart(2, '0')}`
          : undefined
        return { surface, station, shape, ...profile, naca4 }
      }))
    } else {
      summary.dimensions = values(rows, ['Length'], 'Design')
      const sizes = await Promise.all(selected.map(({ id }) => Promise.all([
        model.call<number>('liveXSecWidth', id), model.call<number>('liveXSecHeight', id),
      ])))
      if (sizes.length) {
        summary.dimensions.Width = number(Math.max(...sizes.map(([width]) => width)))
        summary.dimensions.Height = number(Math.max(...sizes.map(([, height]) => height)))
      }
    }
  }
  let control_count = 0
  if (subs.length) {
    const entries = await Promise.all(subs.slice(0, 32).map(async id => ({ id, type: await model.call<number>('liveSubSurfType', id) })))
    control_count = entries.filter(item => item.type === 3).length // SS_CONTROL
    if (entries.length < subs.length) summary.truncated = true
    if (detailed) {
      summary.subsurfaces = await Promise.all(entries.map(async item => {
        const [name, parms] = await Promise.all([
          model.call<string>('liveSubSurfName', item.id),
          model.call<string[]>('liveSubSurfParmIDs', item.id).then(model.getParms),
        ])
        return { ...item, name, range: values(parms, ['UStart', 'UEnd', 'Length_C_Start', 'Length_C_End']) }
      }))
    }
  }
  const part: PartSummary = { type, dimensions: summary.dimensions, control_count }
  if (summary.airfoils?.length) part.airfoil_brief = summary.airfoils
  if (!detailed && finite(summary.mass_properties.PointMass)) {
    const [total, primary] = await Promise.all([
      model.api<number>('GetTotalNumSurfs', 'I', id),
      model.call<number>('liveNumMainSurfs', id),
    ])
    if (primary > 0 && total >= primary) part.stored_mass_kg = number(summary.mass_properties.PointMass * total / primary)
  }
  return { summary, part }
}

export function boundGeometrySummary(summary: GeometrySummary): GeometrySummary {
  while (bytes(summary) >= 1800) {
    summary.truncated = true
    if (summary.drivers && Object.keys(summary.drivers).length > 1) {
      delete summary.drivers[Object.keys(summary.drivers).at(-1)!]
    } else if (summary.airfoils && summary.airfoils.length > 2) {
      summary.airfoils.pop()
    } else if (summary.sets?.length) {
      summary.sets.pop()
    } else if (summary.subsurfaces?.length) {
      summary.subsurfaces.pop()
    } else {
      break
    }
  }
  return summary
}

export async function inspectVehicleSummary(model: ModelQueries, named_sets: NamedSet[]): Promise<VehicleSummary> {
  const [ids, settings] = await Promise.all([
    model.api<string[]>('GetControlSurfaceGroupIDVec', 'V0'),
    model.sweepSettingContainer(),
  ])
  const [control_groups, rows] = await Promise.all([
    Promise.all(ids.slice(0, 32).map(async id => {
      const [name, parameters] = await Promise.all([
        model.api<string>('GetVSPAEROControlGroupNameByID', 'S', id),
        model.containerParms(id),
      ])
      return { id, name, ...values(parameters, ['ActiveFlag']),
        gains: values(parameters, parameters.map(row => row.name).filter(name => /^Surf_.+_Gain$/.test(name))) }
    })),
    model.containerParms(settings),
  ])
  return { named_sets, control_groups, vspaero_brief: values(rows, vspaeroKeys, 'VSPAERO'),
    mass_scope: 'Stored PointMass across symmetric copies, assuming kg. Density and shell mass require comp_mass.',
    ...(ids.length > control_groups.length ? { truncated: true } : {}) }
}

export function boundVehicleSummary(vehicle: VehicleSummary, geometries: VehiclePart[]) {
  const parts = geometries.map(({ id, name, summary }) => ({ id, name, summary })).filter(part => part.summary)
  while (bytes({ ...vehicle, geometries: parts }) >= 2200) {
    vehicle.truncated = true
    if (vehicle.named_sets.length) vehicle.named_sets.pop()
    else if (vehicle.control_groups.length) vehicle.control_groups.pop()
    else if (parts.length) {
      const part = parts.pop()!
      delete geometries.find(geometry => geometry.id === part.id)?.summary
    } else break
  }
  return vehicle
}
