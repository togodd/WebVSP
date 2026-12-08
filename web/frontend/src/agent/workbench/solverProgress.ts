import { translate, type Locale } from '../../i18n'

export type SolverProgressSummary = {
  caseIndex?: number
  caseCount?: number
  alphaDeg?: number
  wakeIteration?: number
  residual?: number
}

const lastNumber = (text: string, pattern: RegExp) => {
  const matches = [...text.matchAll(pattern)]
  const value = matches.at(-1)?.[1]
  if (value === undefined) return undefined
  const number = Number(value)
  return Number.isFinite(number) ? number : undefined
}

/** Parse only values actually present in VSPAERO's streamed text. */
export function parseSolverProgress(detail: unknown): SolverProgressSummary {
  if (typeof detail !== 'string' || !detail.trim()) return {}
  const caseMatch = [...detail.matchAll(/(?:case|solution|point)\s*:?\s*(\d+)\s*(?:\/|of)\s*(\d+)/gi)].at(-1)
  return {
    caseIndex: caseMatch ? Number(caseMatch[1]) : undefined,
    caseCount: caseMatch ? Number(caseMatch[2]) : undefined,
    alphaDeg: lastNumber(detail, /(?:alpha|aoa|α)\s*(?:=|:)\s*(-?\d+(?:\.\d+)?)/gi),
    wakeIteration: lastNumber(detail, /(?:wake\s*(?:iteration|iter|step)|iteration)\s*(?:=|:)?\s*(\d+)/gi),
    residual: lastNumber(detail, /(?:log10\s*\(?\s*(?:max\s*)?residual\s*\)?|max\s*residual|residual)\s*(?:=|:)?\s*(-?\d+(?:\.\d+)?(?:e[-+]?\d+)?)/gi),
  }
}

export function solverProgressText(summary: SolverProgressSummary, locale: Locale = 'en') {
  const parts = []
  if (summary.caseIndex !== undefined) {
    parts.push(`${translate('solverProg.case', undefined, locale)} ${summary.caseIndex}${summary.caseCount !== undefined ? `/${summary.caseCount}` : ''}`)
  }
  if (summary.alphaDeg !== undefined) parts.push(`α=${summary.alphaDeg}°`)
  if (summary.wakeIteration !== undefined) parts.push(`${translate('solverProg.wake', undefined, locale)} ${summary.wakeIteration}`)
  if (summary.residual !== undefined) parts.push(`${translate('solverProg.log10Residual', undefined, locale)} ${summary.residual}`)
  return parts.join(' · ')
}

/**
 * Stateful line-aware VSPAERO stdout progress tracker:
 * - Reads startup `Number of Machs / AoAs / Betas` counts without mistaking startup `AoA:` echo lines for active solve state.
 * - Tracks `Solving... Mach: ... Alpha: ...` cases as well as `Calculating ... case: i of N` derivative cases.
 * - Merges parsed fields across chunks and enforces monotonic progress in [0.04, 0.98].
 */
export function createVspaeroProgressTracker() {
  let nMach = 1
  let nAoa = 1
  let nBeta = 1
  let sawCounts = false
  let solveStarted = false
  let steadyCaseIdx = 0
  let maxProgress = 0
  let lineBuf = ''
  const state: SolverProgressSummary = {}

  const push = (chunk: string): { text: string; progress?: number } | null => {
    lineBuf += chunk
    const lines = lineBuf.split(/\r?\n/)
    lineBuf = lines.pop() ?? ''
    let changed = false

    for (const rawLine of lines) {
      const line = rawLine.trim()
      if (!line) continue

      const machM = line.match(/^Number\s+of\s+Machs\s*:\s*(\d+)/i)
      if (machM) {
        nMach = Math.max(1, Number(machM[1]))
        sawCounts = true
        continue
      }
      const aoaM = line.match(/^Number\s+of\s+AoAs\s*:\s*(\d+)/i)
      if (aoaM) {
        nAoa = Math.max(1, Number(aoaM[1]))
        sawCounts = true
        continue
      }
      const betaM = line.match(/^Number\s+of\s+Betas\s*:\s*(\d+)/i)
      if (betaM) {
        nBeta = Math.max(1, Number(betaM[1]))
        sawCounts = true
        continue
      }

      // Real VSPAERO steady case header: "Solving... Mach: 0.20000 ... Alpha: 4.00000 ... Beta: 0.00000"
      const solvingM = line.match(/Solving\.\.\..*Alpha\s*:\s*(-?\d+(?:\.\d+)?)/i)
      if (solvingM) {
        solveStarted = true
        steadyCaseIdx += 1
        state.caseIndex = steadyCaseIdx
        state.caseCount = sawCounts ? Math.max(steadyCaseIdx, nMach * nAoa * nBeta) : state.caseCount
        state.alphaDeg = Number(solvingM[1])
        state.wakeIteration = undefined
        changed = true
        continue
      }

      // Stability / control derivative case header: "Calculating ... case: 3 of 7"
      const caseM = line.match(/(?:case|solution|point)\s*:?\s*(\d+)\s*(?:\/|of)\s*(\d+)/i)
      if (caseM) {
        solveStarted = true
        state.caseIndex = Number(caseM[1])
        state.caseCount = Number(caseM[2])
        changed = true
      }

      if (!solveStarted && /^AoA\s*:/i.test(line)) {
        // Ignore startup AoA list echoes before the solver starts Case 1
        continue
      }

      if (solveStarted) {
        const parsed = parseSolverProgress(line)
        if (parsed.alphaDeg !== undefined) {
          state.alphaDeg = parsed.alphaDeg
          changed = true
        }
        if (parsed.wakeIteration !== undefined) {
          state.wakeIteration = parsed.wakeIteration
          changed = true
        }
        if (parsed.residual !== undefined) {
          state.residual = parsed.residual
          changed = true
        }
      }
    }

    if (!changed) return null
    let progress: number | undefined
    if (state.caseCount && state.caseCount > 0 && state.caseIndex) {
      const rawProg = Math.min(0.98, Math.max(0.04, (state.caseIndex - 0.5) / state.caseCount))
      if (rawProg >= maxProgress) {
        maxProgress = rawProg
      }
      progress = maxProgress
    }
    return { text: solverProgressText(state), progress }
  }

  return { push }
}
