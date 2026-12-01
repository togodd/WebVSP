import { describe, expect, it } from 'vitest'
import { matchesParameterQuery, parameterQueryTerms } from './inspection'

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
})
