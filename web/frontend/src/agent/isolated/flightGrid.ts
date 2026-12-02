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

export function nativeFlightGrid(grid: NativeAnalysisOptions['flight_grid'], inputs: Record<string, string | number>, alphaCount: number) {
  const beta = nativeAxis(grid?.beta_deg, Number(inputs.BetaStart), 'Beta', -90, 90)
  const mach = nativeAxis(grid?.mach, Number(inputs.MachStart), 'Mach', 0, 5)
  const reynolds = nativeAxis(grid?.reynolds, Number(inputs.ReCref), 'Reynolds', 1, 1e12)
  if (beta.length * mach.length * reynolds.length * alphaCount > 41) throw new Error('Native flight grid exceeds 41 cases')
  return { BetaStart: beta[0], BetaEnd: beta[beta.length - 1], BetaNpts: beta.length,
    MachStart: mach[0], MachEnd: mach[mach.length - 1], MachNpts: mach.length,
    ReCref: reynolds[0], ReCrefEnd: reynolds[reynolds.length - 1], ReCrefNpts: reynolds.length }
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
