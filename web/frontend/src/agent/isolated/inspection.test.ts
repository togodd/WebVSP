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
