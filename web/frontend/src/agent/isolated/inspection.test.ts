import { describe, expect, it } from 'vitest'
import type { ModelQueries } from './model'
import type { DesignParameter } from './types'
import {
  isWingSourceStationParameter,
  matchesParameterQuery,
  parameterQueryTerms,
  rankParameters,
  selectInspectionParameters,
  createInspector,
} from './inspection'

describe('parameter query matching', () => {
  const taper = {
    name: 'Taper',
    group: 'XSec_1',
    groupName: 'XSec',
  }
  const totalArea = {
    name: 'TotalArea',
    group: 'WingGeom',
    groupName: 'WingGeom',
  }
  const xform = {
    name: 'X_Rel_Location',
    group: 'XForm',
    groupName: 'XForm',
  }

  it('accepts the alternative spelling models commonly send', () => {
    expect(parameterQueryTerms('Chord | Span,Area')).toEqual([
      'chord',
      'span',
      'area',
    ])
    expect(matchesParameterQuery(taper, 'Chord|Span|Taper|Area')).toBe(true)
    expect(matchesParameterQuery(totalArea, 'Chord|Area')).toBe(true)
    expect(matchesParameterQuery(xform, 'Chord|Area')).toBe(false)
  })

  it('keeps plain substring queries case insensitive', () => {
    expect(matchesParameterQuery(totalArea, 'total')).toBe(true)
    expect(matchesParameterQuery(taper, 'XSEC_1')).toBe(true)
  })

  it('identifies non-driving wing source-station panel parameters', () => {
    expect(isWingSourceStationParameter('Wing', {
      name: 'Root_Chord',
      group: 'XSec_0',
      groupName: 'XSec',
    })).toBe(true)
    expect(isWingSourceStationParameter('Wing', taper)).toBe(false)
    expect(isWingSourceStationParameter('Fuselage', {
      name: 'Length',
      group: 'XSec_0',
      groupName: 'XSec',
    })).toBe(false)
  })

  it('ranks controlling wing planform drivers ahead of boolean flags and endcaps', () => {
    const ordered = rankParameters('Wing', [
      { name: 'RelativeDihedralFlag', group: 'WingGeom', groupName: 'WingGeom', type: 2, active: true },
      { name: 'CapUMaxSweepFlag', group: 'EndCap', groupName: 'EndCap', type: 2, active: true },
      { name: 'Mass_Area', group: 'Mass_Props', groupName: 'Mass_Props', type: 0, active: true },
      { name: 'InLEDihedral', group: 'XSec_0', groupName: 'XSec', type: 0, active: true },
      { name: 'TotalArea', group: 'WingGeom', groupName: 'WingGeom', type: 0, active: true },
      { name: 'Root_Chord', group: 'XSec_1', groupName: 'XSec', type: 0, active: true },
      { name: 'Tip_Chord', group: 'XSec_1', groupName: 'XSec', type: 0, active: true },
    ])
    expect(ordered.slice(0, 3).map((p) => `${p.name}@${p.group}`)).toEqual([
      'TotalArea@WingGeom',
      'Root_Chord@XSec_1',
      'Tip_Chord@XSec_1',
    ])
    expect(ordered.slice(-2).map((p) => p.name)).toEqual([
      'RelativeDihedralFlag',
      'CapUMaxSweepFlag',
    ])
  })

  it('keeps exact names first and unions them with a ranked query', () => {
    const parameter = (
      id: string,
      name: string,
      group: string,
      type: number,
      value: number,
    ): DesignParameter => ({
      id, name, group, groupName: group.startsWith('XSec_') ? 'XSec' : group,
      type, active: true, value, container: id, lower: null, upper: null,
    })
    const catalogue = [
      parameter('flag', 'RelativeTwistFlag', 'WingGeom', 2, 1),
      parameter('total', 'TotalArea', 'WingGeom', 0, 2),
      parameter('root', 'Root_Chord', 'XSec_1', 0, .5),
      parameter('tip', 'Tip_Chord', 'XSec_1', 0, .3),
      parameter('taper', 'Taper', 'XSec_1', 0, .6),
      parameter('source', 'Root_Chord', 'XSec_0', 0, 1),
    ]
    const chosen = selectInspectionParameters(
      [...catalogue],
      'Wing',
      ['TotalArea', 'Root_Chord'],
      'Chord|Span|Area|Taper',
    )
    expect(chosen.parameters.slice(0, 3).map((parameter) => parameter.id)).toEqual([
      'total',
      'root',
      'tip',
    ])
    expect(chosen.parameters.some((parameter) => parameter.id === 'source')).toBe(false)
    expect(chosen.parameters.findIndex((parameter) => parameter.id === 'taper')).toBeGreaterThan(2)
    const exactOnly = selectInspectionParameters(
      catalogue,
      'Wing',
      ['TotalArea', 'Root_Chord'],
    )
    expect(exactOnly.parameters.map((parameter) => parameter.id)).toEqual([
      'total',
      'root',
    ])
  })

  it('returns native named-set membership for a frozen candidate', async () => {
    const call = async (op: string, _id = '', _b = '', value = 0) => {
      if (op === 'liveNumSets') return 2
      if (op === 'liveSetName') return value === 0 ? 'All' : 'Lifting surfaces'
      if (op === 'liveGeomSetAtIndex') return value === 1 ? ['wing'] : ['wing', 'detached']
      if (op === 'geomXSecs') return [{ id: 'surface', xsecs: [] }]
      throw new Error(`Unexpected native call ${op}`)
    }
    const model = {
      call,
      getParms: async () => [],
      getSurfaces: async () => [],
      parameterIds: async () => [],
      geometryTreeWithOrigins: async () => ({ geoms: [{ id: 'wing', type: 'WING', name: 'Wing' }] }),
      sweepSettingContainer: async () => 'settings',
      settingParm: async () => { throw new Error('not used') },
      sweepConfigKeys: [],
      containerId: async () => 'container',
      containerParms: async () => [],
      api: async () => '',
    } as unknown as ModelQueries
    const inspect = createInspector(model, 'a'.repeat(64))
    const result = await inspect({
      geometry_id: 'wing', include: ['sets'], offset: 0, limit: 20,
    })
    expect(result.sets).toEqual([
      { index: 0, name: 'All', geometry_ids: ['wing'] },
      { index: 1, name: 'Lifting surfaces', geometry_ids: ['wing'] },
    ])
  })
})

it('returns native semantic summaries for a wing and its frozen vehicle', async () => {
  const parm = (name: string, group: string, value: number, active = true): DesignParameter => ({
    id: group + name, name, group, groupName: group, value, active,
    container: 'owner', lower: null, upper: null, type: 0,
  })
  const analysis = [parm('Sref', 'VSPAERO', 2.2), parm('GeomSet', 'VSPAERO', 3)]
  const rows: Record<string, DesignParameter[]> = {
    wing: [
      parm('TotalProjectedSpan', 'WingGeom', 5), parm('TotalArea', 'WingGeom', 2.2),
      parm('Sweep', 'XSec_1', 15), parm('Sweep_Location', 'XSec_1', 0),
      parm('Span', 'XSec_1', 2.5, false), parm('Sweep', 'XSec_0', 90),
      parm('PointMass', 'Mass_Props', 2),
    ],
    root: [parm('Camber', 'XSecCurve_0', .02), parm('CamberLoc', 'XSecCurve_0', .4), parm('ThickChord', 'XSecCurve_0', .12)],
    tip: [parm('ThickChord', 'XSecCurve_1', .12)],
    flap: [parm('UStart', 'SS_Control', .2), parm('UEnd', 'SS_Control', .8)],
    body: [parm('Length', 'Design', 4)],
    prop: [parm('Diameter', 'Design', 1.6), parm('NumBlade', 'Design', 3), parm('Y_Rel_Rotation', 'XForm', 90)],
    settings: analysis,
    group: [parm('ActiveFlag', 'ControlSurfaceGroup', 1), parm('Surf_flap_1_Gain', 'ControlSurfaceGroup', -1)],
  }
  const geoms = [
    { id: 'wing', name: 'Wing', type: 'Wing', parent: 'body' },
    { id: 'body', name: 'Body', type: 'Fuselage', parent: null },
    { id: 'prop', name: 'Prop', type: 'Prop', parent: 'body' },
  ]
  const surfaces = (id: string) => [{ id: id + '-surface', xsecs: id === 'wing' ? ['root', 'tip'] : ['nose', 'cabin'] }]
  const model = {
    geometryTreeWithOrigins: async () => ({ geoms }),
    getSurfaces: async (id: string) => surfaces(id),
    parameterIds: async (id: string, section?: string) => [section ?? id],
    getParms: async (ids: string[]) => ids.flatMap(id => rows[id] ?? []),
    sweepSettingContainer: async () => 'settings',
    containerParms: async (id: string) => rows[id],
    api: async (name: string, shape: string) => {
      const replies: Record<string, unknown> = {
        'GetControlSurfaceGroupIDVec:V0': ['group'],
        'GetVSPAEROControlGroupNameByID:S': 'Flaps',
        'GetTotalNumSurfs:I': 2,
      }
      const key = `${name}:${shape}`
      if (!(key in replies)) throw new Error(`Unexpected native API ${key}`)
      return replies[key]
    },
    call: async (op: string, id = '', _b = '', index = 0) => ({
      liveNumSets: 5, liveSetName: index === 3 ? 'Lifting surfaces' : 'Set_1',
      liveGeomSetAtIndex: index === 3 ? ['wing'] : [],
      liveSubSurfs: id === 'wing' ? ['flap'] : [],
      liveSubSurfType: 3, liveSubSurfName: 'Flap', liveSubSurfParmIDs: ['flap'],
      liveNumMainSurfs: 1, liveXSecShape: 7,
      liveXSecWidth: id === 'nose' ? 0 : .6, liveXSecHeight: id === 'nose' ? 0 : .7,
      liveGeomBBoxMin: [0, 0, 0], liveGeomBBoxMax: [1, 1, 1],
    })[op],
  } as unknown as ModelQueries
  const inspect = createInspector(model, 'a'.repeat(64))
  const wing = await inspect({ geometry_id: 'wing', offset: 0, limit: 20 })
  expect(wing.semantic_summary).toMatchObject({
    dimensions: { TotalProjectedSpan: 5, TotalArea: 2.2 },
    mass_properties: { PointMass: 2 },
    drivers: { XSec_1: { Sweep: 15, Sweep_Location: 0 } },
    airfoils: [{ station: 0, shape: 7, naca4: "2412", Camber: .02, CamberLoc: .4, ThickChord: .12 },
      { station: 1, shape: 7, ThickChord: .12 }],
    sets: ['Lifting surfaces'],
    subsurfaces: [{ id: 'flap', name: 'Flap', range: { UStart: .2, UEnd: .8 } }],
  })
  expect(wing.semantic_summary?.drivers).toEqual({ XSec_1: { Sweep: 15, Sweep_Location: 0 } })
  expect((await inspect({ geometry_id: 'wing', parameter_names: ['Sweep'], offset: 0, limit: 20 })).semantic_summary).toBeUndefined()

  const vehicle = await inspect({ offset: 0, limit: 20 })
  expect(vehicle.geometries).toMatchObject([
    { id: 'wing', summary: { dimensions: { TotalArea: 2.2 }, control_count: 1, stored_mass_kg: 4 } },
    { id: 'body', summary: { dimensions: { Length: 4, Width: .6, Height: .7 } } },
    { id: 'prop', summary: { dimensions: { Diameter: 1.6, NumBlade: 3, Y_Rel_Rotation: 90 } } },
  ])
  expect(vehicle.vehicle_summary).toMatchObject({
    named_sets: [{ index: 3, name: 'Lifting surfaces', geometry_ids: ['wing'] }],
    control_groups: [{ id: 'group', name: 'Flaps', ActiveFlag: 1, gains: { Surf_flap_1_Gain: -1 } }],
    vspaero_brief: { Sref: 2.2, GeomSet: 3 },
  })
  const batch = await inspect({ geometry_ids: ['wing', 'body'], offset: 0, limit: 20 })
  expect(batch.parts?.map(({ geometry }) => geometry.id)).toEqual(['wing', 'body'])
  expect(batch.geometries).toMatchObject(vehicle.geometries!.slice(0, 2).map(({ id, summary }) => ({ id, summary })))
  expect(batch.vehicle_summary).toMatchObject({ vspaero_brief: { Sref: 2.2 } })
  const focused = await inspect({ geometry_id: 'wing', include: ['summary'], offset: 0, limit: 20 })
  expect(focused.geometry?.id).toBe('wing')
  expect(focused.vehicle_summary?.geometries?.map(({ id }) => id)).toEqual(['wing', 'body', 'prop'])
  const bytes = (value: unknown) => new TextEncoder().encode(JSON.stringify(value)).length
  expect(bytes(focused.vehicle_summary)).toBeLessThan(2200)
  expect(bytes(wing.semantic_summary)).toBeLessThan(1800)
  expect(bytes({ ...vehicle.vehicle_summary, geometries: vehicle.geometries?.map(({ id, summary }) => ({ id, summary })) })).toBeLessThan(2200)
})
