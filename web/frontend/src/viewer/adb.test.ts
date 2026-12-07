import { expect, test } from 'vitest'
import { bestLdCase, parseCases, parsePolar, polarRow } from './adb'

test('selects the case with the largest finite lift-to-drag ratio', () => {
  const cases = parseCases('0.1 0 0\n0.1 2 0\n0.1 4 0')
  const polar = parsePolar(`Beta Mach AoA CL CD L/D
0 0.1 0 0.20 0.020 10
0 0.1 2 0.40 0.020 20
0 0.1 4 0.55 0.030 18.3`)
  expect(polar).not.toBeNull()
  expect(bestLdCase(cases, polar)).toBe(1)
  expect(bestLdCase(cases, null)).toBe(0)
})

test('preserves symmetric-wing AoA=0 polar row with -nan E and matches incompressible 0.001f Mach clamp', () => {
  const polar = parsePolar(`Beta Mach AoA CLtot CDtot L/D E
0.000 0.000 0.000 0.000 0.0038 0.000 -nan
0.000 0.000 5.000 0.176 0.0072 24.45 0.92`)
  expect(polar).not.toBeNull()
  expect(polar!.rows).toHaveLength(2)
  const row0 = polarRow(polar!, Math.fround(0.001), 0, 0)
  expect(row0).not.toBeNull()
  expect(row0!.CDtot).toBeCloseTo(0.0038, 4)
  expect(Number.isNaN(row0!.E)).toBe(true)
  const row1 = polarRow(polar!, Math.fround(0.001), 5, 0)
  expect(row1).not.toBeNull()
  expect(row1!['L/D']).toBeCloseTo(24.45, 2)
})
