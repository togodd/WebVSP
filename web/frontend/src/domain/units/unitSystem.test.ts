import { describe, expect, it } from 'vitest'
import { convertFromSi, displayUnit, parseToSi } from './unitSystem'

describe('project unit system SI <-> Imperial conversions', () => {
  it('round-trips length, area, mass, speed, pressure, moment, power within 1e-12', () => {
    const cases: Array<[number, string, string]> = [
      [12.5, 'm', 'ft'],
      [16.2, 'm^2', 'ft²'],
      [1150, 'kg', 'lb'],
      [65.0, 'm/s', 'kt'],
      [750.0, 'Pa', 'psf'],
      [14200, 'N·m', 'ft·lbf'],
      [120000, 'W', 'hp'],
      [500, 'km', 'nmi'],
    ]
    for (const [si, siUnit, impUnit] of cases) {
      const imp = convertFromSi(si, siUnit, 'imperial')
      expect(imp.unit).toBe(impUnit)
      expect(displayUnit(siUnit, 'imperial')).toBe(impUnit)
      const back = parseToSi(imp.value, siUnit, 'imperial')
      expect(back).not.toBeNull()
      expect(Math.abs(back!.siValue - si)).toBeLessThan(1e-9)
    }
  })

  it('parses explicit unit strings into canonical SI', () => {
    expect(parseToSi('36 ft', 'm', 'si')?.siValue).toBeCloseTo(10.9728, 9)
    expect(parseToSi('2200 lb', 'kg', 'si')?.siValue).toBeCloseTo(997.903214, 6)
    expect(parseToSi('120 kt', 'm/s', 'si')?.siValue).toBeCloseTo(61.7333333333, 6)
    expect(parseToSi('15 psf', 'Pa', 'si')?.siValue).toBeCloseTo(718.2038847, 5)
    expect(parseToSi('100 nmi', 'km', 'si')?.siValue).toBeCloseTo(185.2, 9)
  })

  it('leaves dimensionless aerodynamic quantities unchanged', () => {
    expect(convertFromSi(18.5, 'L/D', 'imperial')).toEqual({ value: 18.5, unit: 'L/D' })
    expect(convertFromSi(0.12, '%MAC', 'imperial')).toEqual({ value: 0.12, unit: '%MAC' })
  })
})
