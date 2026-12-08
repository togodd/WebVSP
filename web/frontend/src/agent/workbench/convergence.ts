/** One shared convergence policy for receipts, plots and delivery cards. */
import { translate, useLocale, type Locale } from '../../i18n'

export const CONCEPT_MAX_LOG10_RESIDUAL = -0.05
export const TIGHT_MAX_LOG10_RESIDUAL = -3
export const STANDARD_MAX_LOG10_RESIDUAL = -2

export type ConvergenceGrade = 'tight' | 'standard' | 'coarse' | 'diverged' | 'unknown'

export function convergenceLabel(
  grade: ConvergenceGrade | undefined,
  locale: Locale = useLocale.getState().locale,
): string {
  if (grade === 'tight') return translate('conv.tight', undefined, locale)
  if (grade === 'standard') return translate('conv.standard', undefined, locale)
  if (grade === 'coarse') return translate('conv.coarse', undefined, locale)
  if (grade === 'diverged') return translate('conv.diverged', undefined, locale)
  return translate('conv.unknown', undefined, locale)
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
