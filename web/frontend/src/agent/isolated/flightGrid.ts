import type { NativeAnalysisOptions } from './types'
import { finite, near } from './utils'

export function nativeAxis(values: number[] | undefined, fallback: number, name: string, minimum: number, maximum: number) {
  const axis = values ?? [fallback]
  if (!axis.length || axis.length > 41 || axis.some(value => !finite(value) || value < minimum || value > maximum))
    throw new Error(`Invalid ${name} grid`)
  const step = axis.length > 1 ? (axis[axis.length - 1] - axis[0]) / (axis.length - 1) : 0
  if (axis.length > 1 && (step <= 0 || axis.some((value, i) => !near(value, axis[0] + i * step, 1e-9))))
    throw new Error(`${name} must be an increasing, uniformly spaced native sweep grid`)
  return axis
}

export function nativeFlightGrid(grid: NativeAnalysisOptions['flight_grid'],
  inputs: Record<string, string | number>, overrides: Record<string, number>, alphaCount: number) {
  const result: Record<string, number> = {}
  let count = alphaCount
  const axes = [
    [grid?.beta_deg, 'BetaStart', 'BetaEnd', 'BetaNpts', 'Beta', -90, 90],
    [grid?.mach, 'MachStart', 'MachEnd', 'MachNpts', 'Mach', 0, 5],
    [grid?.reynolds, 'ReCref', 'ReCrefEnd', 'ReCrefNpts', 'Reynolds', 1, 1e12],
  ] as const
  for (const [values, start, end, points, name, minimum, maximum] of axes) {
    const wanted = { ...inputs, ...overrides }
    const n = Number(wanted[points])
    if (!values && (!Number.isInteger(n) || n < 1 || n > 41)) throw new Error(`Invalid native ${name} point count: ${n}.`)
    const axis = nativeAxis(values ?? expandedAxis(wanted, start, end, points), Number(wanted[start]), name, minimum, maximum)
    count *= axis.length
    for (const [key, value] of [[start, axis[0]], [end, axis.at(-1)!], [points, axis.length]] as const) {
      if (values && overrides[key] !== undefined && overrides[key] !== value)
        throw new Error(`Explicit ${key}=${overrides[key]} conflicts with flight_grid ${name} value ${value}.`)
      result[key] = value
    }
  }
  if (count > 41) throw new Error(`Effective VSPAERO flight grid has ${count} cases; maximum is 41.`)
  return result
}

export function expandedAxis(inputs: Record<string, string | number>, start: string, end: string, count: string) {
  const n = Number(inputs[count]), lo = Number(inputs[start]), hi = Number(inputs[end])
  return Array.from({ length: n }, (_, i) => lo + (n === 1 ? 0 : i * (hi - lo) / (n - 1)))
}

export function expectedFlightCases(inputs: Record<string, string | number>) {
  const cases: { alpha: number; beta: number; mach: number; reynolds: number }[] = []
  for (const alpha of expandedAxis(inputs, 'AlphaStart', 'AlphaEnd', 'AlphaNpts'))
    for (const beta of expandedAxis(inputs, 'BetaStart', 'BetaEnd', 'BetaNpts'))
      for (const mach of expandedAxis(inputs, 'MachStart', 'MachEnd', 'MachNpts'))
        for (const reynolds of expandedAxis(inputs, 'ReCref', 'ReCrefEnd', 'ReCrefNpts')) cases.push({ alpha, beta, mach, reynolds })
  return cases
}

export function sameFlightCase(actual: { alpha: number; beta: number; mach: number; reynolds: number }, expected: typeof actual) {
  return near(actual.alpha, expected.alpha, 2e-5) && near(actual.beta, expected.beta, 2e-5) &&
    (near(actual.mach, expected.mach, 1e-6) || expected.mach < .001 && near(actual.mach, .001, 1e-6)) &&
    near(actual.reynolds, expected.reynolds, 1)
}
