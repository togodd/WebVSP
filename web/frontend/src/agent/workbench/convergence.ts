/** One shared convergence policy for receipts, plots and delivery cards. */
export const CONCEPT_MAX_LOG10_RESIDUAL = -0.05
export const TIGHT_MAX_LOG10_RESIDUAL = -3
export const STANDARD_MAX_LOG10_RESIDUAL = -2

export type ConvergenceGrade = 'tight' | 'standard' | 'coarse' | 'diverged' | 'unknown'

export function convergenceLabel(grade: ConvergenceGrade | undefined, zh: boolean): string {
  if (grade === 'tight') return zh ? '严格收敛' : 'Tight'
  if (grade === 'standard') return zh ? '标准收敛' : 'Standard'
  if (grade === 'coarse') return zh ? '探索性（未达标准收敛）' : 'Exploratory (not standard)'
  if (grade === 'diverged') return zh ? '未收敛' : 'Not converged'
  return zh ? '未记录残差' : 'Residual not recorded'
}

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
