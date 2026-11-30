import { expect, test } from 'vitest'
import { bestLdCase, parseCases, parsePolar } from './adb'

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
