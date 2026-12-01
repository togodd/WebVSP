import { expect, it } from 'vitest'
import { ProgramDiagnostics } from './programDiagnostics'

it('retains early failure lines and flow context when later output is verbose', () => {
  const log = new ProgramDiagnostics()
  log.push('FATAL: invalid geometry\n')
  log.push('ordinary progress\n'.repeat(1000))
  log.push('last complete line\n')
  const result = log.summary('Mach = 0.05\nAoA = 2\nother = 5', { GeomSet: -1, ThinGeomSet: 3 })
  expect(result).toContain('FATAL: invalid geometry')
  expect(result).toContain('last complete line')
  expect(result).toContain('ThinGeomSet":3')
  expect(result).toContain('Mach = 0.05')
  expect(result).not.toContain('other = 5')
  expect(result.length).toBeLessThan(5000)
})

it('reassembles split error lines and bounds output without slicing a normal line', () => {
  const log = new ProgramDiagnostics()
  log.push('Un')
  log.push('able to read mesh\n')
  log.push('ok\n'.repeat(10000))
  expect(log.summary('')).toMatch(/^Unable to read mesh\nok$/)
})
