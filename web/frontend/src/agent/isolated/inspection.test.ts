import { describe, expect, it } from 'vitest'
import {
  isWingSourceStationParameter,
  matchesParameterQuery,
  parameterQueryTerms,
  rankParameters,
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
})
