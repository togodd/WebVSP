/** One shared convergence policy for receipts, plots and delivery cards. */
export const CONCEPT_MAX_LOG10_RESIDUAL = -1
export const TIGHT_MAX_LOG10_RESIDUAL = -3
export const STANDARD_MAX_LOG10_RESIDUAL = -2

export type ConvergenceGrade = 'tight' | 'standard' | 'coarse' | 'diverged' | 'unknown'

export function convergenceGrade(value: unknown): ConvergenceGrade {
  if (typeof value !== 'number' || !Number.isFinite(value)) return 'unknown'
  if (value <= TIGHT_MAX_LOG10_RESIDUAL) return 'tight'
  if (value <= STANDARD_MAX_LOG10_RESIDUAL) return 'standard'
  if (value <= CONCEPT_MAX_LOG10_RESIDUAL) return 'coarse'
  return 'diverged'
}

export function acceptableConvergence(value: unknown): boolean {
  return typeof value === 'number' && Number.isFinite(value) && value <= CONCEPT_MAX_LOG10_RESIDUAL
}
