import { utf8ByteLength } from '../../lib/packet'
import type { ModelQueries } from './model'
import type { DesignParameter } from './types'
import { finite } from './utils'

const wingDimensions = ['TotalProjectedSpan', 'TotalArea', 'TotalChord', 'TotalAR']
const wingDrivers = ['Span', 'Area', 'Root_Chord', 'Tip_Chord', 'Taper', 'Sweep',
  'Sweep_Location', 'Dihedral', 'Twist', 'InLEMode', 'OutLEMode', 'InTEMode', 'OutTEMode']
const massKeys = ['PointMass', 'Mass_Area', 'Density']
const vspaeroKeys = ['GeomSet', 'ThinGeomSet', 'Sref', 'bref', 'cref', 'RefFlag',
  'MachStart', 'ReCref', 'Vinf', 'Rho', 'WakeNumIter']

const number = (value: number) => Number(value.toPrecision(10))
const bytes = (value: unknown) => utf8ByteLength(JSON.stringify(value))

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
  airfoils?: Array<{ surface: number; station: number; shape: number; naca4?: string; CamberInputFlag?: number; Camber?: number; CamberLoc?: number; ThickChord?: number; parameters?: Record<string, number>; cst_coefficients?: { upper: number[]; lower: number[] } }>
  subsurfaces?: Array<{ id: string; name: string; type: number; range: Record<string, number> }>
  sections?: Array<{ id: string; surface: number; station: number; shape: number; width: number; height: number; parameters: Record<string, number> }>
  engine_model?: Record<string, number>
  engine_faces?: Record<string, string>
  joint?: { axis: number; angle_deg: number; translation: number; children: string[] }
  bounds?: Array<{ min: number[]; max: number[] }>
  bogies?: Array<{ id: string; parameters: Record<string, number> }>
  scope?: string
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
  const nativeType = geometry.type.toUpperCase()
  const type = nativeType === 'PROPELLER' ? 'PROP' : nativeType
  const { id } = geometry
  const [rows, subs] = await Promise.all([
    catalogue ?? model.parameterIds(id).then(model.getParms),
    model.call<string[]>('liveSubSurfs', id),
  ])
  const summary: GeometrySummary = {
    type: nativeType, dimensions: {}, mass_properties: values(rows, massKeys, 'Mass_Props'),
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
        const family = values(parms, ['ThickChord', 'IdealCl', 'Series', 'A'])
        let cst_coefficients: { upper: number[]; lower: number[] } | undefined
        if (shape === 13) {
          const [upper, lower] = await Promise.all([
            model.api<number[]>('GetUpperCSTCoefs', 'L', id), model.api<number[]>('GetLowerCSTCoefs', 'L', id),
          ])
          if (![...upper,...lower].every(finite)) throw new Error('Invalid native CST coefficients')
          cst_coefficients = { upper: upper.slice(0,32), lower: lower.slice(0,32) }
          if (upper.length > 32 || lower.length > 32) summary.truncated = true
        }
        return { surface, station, shape, ...profile, naca4, parameters: family, ...(cst_coefficients ? {cst_coefficients} : {}) }
      }))
    } else {
      summary.dimensions = values(rows, ['Length'], 'Design')
      const sizes = await Promise.all(selected.map(({ id }) => Promise.all([
        model.call<number>('liveXSecWidth', id), model.call<number>('liveXSecHeight', id),
      ])))
      if (detailed) summary.sections = await Promise.all(selected.map(async (entry, i) => ({
        ...entry, shape: await model.call<number>('liveXSecShape', entry.id), width: sizes[i][0], height: sizes[i][1], parameters: {},
      })))
      if (sizes.length) {
        summary.dimensions.Width = number(Math.max(...sizes.map(([width]) => width)))
        summary.dimensions.Height = number(Math.max(...sizes.map(([, height]) => height)))
      }
    }
  }
  if (type === 'BODYOFREVOLUTION') {
    summary.dimensions = values(rows, ['Diameter', 'Angle', 'Mode', 'A0', 'Amin', 'Ae', 'AminW'], 'Design')
    if (summary.dimensions.Mode === 0 && summary.dimensions.Amin > 0 && finite(summary.dimensions.Ae)) {
      summary.dimensions.sigma_geom = number(summary.dimensions.Ae / summary.dimensions.Amin)
    }
    summary.scope = 'Native BOR geometry; sigma_geom=Ae/Amin, not duct momentum or propulsion.'
  }
  if (type === 'HINGE') {
    summary.dimensions = values(rows, ['PrimaryDir', 'JointRotate', 'JointTranslate', 'JointRotateFlag', 'JointTranslateFlag'], 'Hinge')
    const { geoms } = await model.geometryTree()
    summary.joint = { axis: summary.dimensions.PrimaryDir, angle_deg: summary.dimensions.JointRotate,
      translation: summary.dimensions.JointTranslate, children: geoms.filter(g => g.parent === id).map(g => g.id) }
  }
  if (type === 'STACK') {
    summary.dimensions = values(rows, ['OrderPolicy'], 'Design')
    const surfaces = await model.getSurfaces(id)
    const stations = surfaces.flatMap((s, surface) => s.xsecs.map((id, station) => ({ id, surface, station })))
    if (stations.length > 32) summary.truncated = true
    summary.sections = await Promise.all(stations.slice(0, 32).map(async entry => {
      const [shape, width, height, parameters] = await Promise.all([
        model.call<number>('liveXSecShape', entry.id), model.call<number>('liveXSecWidth', entry.id),
        model.call<number>('liveXSecHeight', entry.id), model.parameterIds(id, entry.id).then(model.getParms),
      ])
      return { ...entry, shape, width, height, parameters: values(parameters, ['XDelta', 'YDelta', 'ZDelta', 'XAbs', 'YAbs', 'ZAbs', 'XRotate', 'YRotate', 'ZRotate']) }
    }))
    summary.engine_model = values(rows, rows.filter(p => p.group === 'EngineModel').map(p => p.name), 'EngineModel')
    if (summary.engine_model.GeomIOType !== 0) {
      summary.engine_faces = Object.fromEntries(await Promise.all(['InletFace', 'InletLip', 'OutletFace', 'OutletLip'].map(async face =>
        [face, await model.api<string>(`GetEngine${face}XSecID`, 'S', id)])))
    }
    summary.scope = 'Native STACK sections/EngineModel stations; areas require explicit PlanarSlice estimates.'
  }
  if (type === 'CONFORMAL') {
    summary.dimensions = values(rows, ['Offset', 'OffSetEnds', 'UTrimFlag', 'UTrimMin', 'UTrimMax', 'ChordTrimFlag', 'ChordTrimMin', 'ChordTrimMax'], 'Design')
    summary.scope = 'Native conformal envelope; no structural strength or usable volume claim.'
  }
  if (type === 'COBRA') {
    summary.dimensions = values(rows, ['XradN', 'YradN', 'PowX', 'ZradNL', 'ZradNU', 'PowNL', 'PowNU', 'XlenA', 'YradA', 'ZradAL', 'ZradAU', 'PowAL', 'PowAU', 'NoseULSymm', 'AftULSymm'], 'Design')
    summary.scope = 'Native procedural COBRA surface; no editable XSecSurf.'
  }
  if (type === 'GEAR') {
    const ids = await model.api<string[]>('GetAllBogies', 'Vs', id)
    summary.dimensions = { ...values(rows, ['m_ModelLenUnits', 'GearConfigMode'], 'Gear'), bogie_count: ids.length }
    summary.bogies = await Promise.all(ids.slice(0, 8).map(async id => ({ id,
      parameters: values(await model.containerParms(id), ['NumAcross', 'NumTandem', 'Spacing', 'Pitch', 'XContactPt', 'YContactPt', 'ZAboveGround', 'TireDiameter', 'TireWidth']) })))
    if (ids.length > 8) summary.truncated = true
  }
  if (detailed && ['BODYOFREVOLUTION', 'STACK', 'CONFORMAL', 'COBRA', 'GEAR'].includes(type)) {
    const count = await model.call<number>('liveNumMainSurfs', id)
    summary.bounds = await Promise.all(Array.from({ length: Math.min(16, count) }, async (_, surface) => ({
      min: await model.call<number[]>('liveGeomBBoxMin', id, '1', surface),
      max: await model.call<number[]>('liveGeomBBoxMax', id, '1', surface),
    })))
    if (count > 16) summary.truncated = true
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
  const part: PartSummary = { type: nativeType, dimensions: summary.dimensions, control_count }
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
    } else if (summary.sections && summary.sections.length > 2) {
      summary.sections.pop()
    } else if (summary.bogies?.length) {
      summary.bogies.pop()
    } else if (summary.bounds && summary.bounds.length > 1) {
      summary.bounds.pop()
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
