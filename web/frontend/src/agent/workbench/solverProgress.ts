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
  const caseMatch = [...detail.matchAll(/(?:case|solution|point)\s*(\d+)\s*(?:\/|of)\s*(\d+)/gi)].at(-1)
  return {
    caseIndex: caseMatch ? Number(caseMatch[1]) : undefined,
    caseCount: caseMatch ? Number(caseMatch[2]) : undefined,
    alphaDeg: lastNumber(detail, /(?:alpha|aoa|α)\s*(?:=|:)\s*(-?\d+(?:\.\d+)?)/gi),
    wakeIteration: lastNumber(detail, /(?:wake\s*(?:iteration|iter|step)|iteration)\s*(?:=|:)?\s*(\d+)/gi),
    residual: lastNumber(detail, /(?:log10\s*\(?\s*(?:max\s*)?residual\s*\)?|max\s*residual|residual)\s*(?:=|:)?\s*(-?\d+(?:\.\d+)?(?:e[-+]?\d+)?)/gi),
  }
}

export function solverProgressText(summary: SolverProgressSummary, l: (cn: string, en: string) => string = (_, en) => en) {
  const parts = []
  if (summary.caseIndex !== undefined) parts.push(`${l('工况', 'case')} ${summary.caseIndex}${summary.caseCount !== undefined ? `/${summary.caseCount}` : ''}`)
  if (summary.alphaDeg !== undefined) parts.push(`α=${summary.alphaDeg}°`)
  if (summary.wakeIteration !== undefined) parts.push(`${l('尾涡迭代', 'wake')} ${summary.wakeIteration}`)
  if (summary.residual !== undefined) parts.push(`${l('log10 残差', 'log10 residual')} ${summary.residual}`)
  return parts.join(' · ')
}
