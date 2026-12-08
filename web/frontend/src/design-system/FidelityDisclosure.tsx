/**
 * D2 Physics Fidelity & Validity Boundary Disclosure Card:
 * Collapsible, calm dark-graphite strip rendered alongside every conceptual or
 * potential-flow engineering result so engineers always see solver level, valid
 * regime, key assumptions, and explicit limitations.
 */
import { useT, type I18nKey } from '../i18n'

export interface FidelityInfo {
  domain: string
  level: string
  title: string
  method: string
  regime: string
  assumptions: string[]
  limitations: string[]
  reference?: string
}

const LEVEL_LABELS: Record<string, { labelKey: I18nKey; cls: string }> = {
  L1_Empirical: { labelKey: 'fidelity.level.l1Empirical', cls: 'is-l1' },
  L2_Conceptual_Analytical: { labelKey: 'fidelity.level.l2Conceptual', cls: 'is-l2' },
  L2_Neural_Surrogate: { labelKey: 'fidelity.level.l2Surrogate', cls: 'is-l2' },
  L3_Inviscid_Potential: { labelKey: 'fidelity.level.l3Inviscid', cls: 'is-l3' },
  L3_Linearized_4DOF: { labelKey: 'fidelity.level.l3Linearized4dof', cls: 'is-l3' },
}

export function FidelityDisclosure({
  fidelity,
  compact = false,
}: {
  fidelity?: FidelityInfo | null
  compact?: boolean
}) {
  const t = useT()
  if (!fidelity) return null
  const lvl = LEVEL_LABELS[fidelity.level]
  const lvlLabel = lvl ? t(lvl.labelKey) : fidelity.level
  const lvlCls = lvl?.cls ?? 'is-l2'
  return (
    <details
      className={`fidelity-disclosure${compact ? ' is-compact' : ''}`}
      data-testid="fidelity-disclosure"
      data-domain={fidelity.domain}
    >
      <summary className="fidelity-summary">
        <span className={`fidelity-level ${lvlCls}`}>{lvlLabel}</span>
        <span className="fidelity-title">{fidelity.title}</span>
        <span className="fidelity-hint">{t('fidelity.validityHint')}</span>
      </summary>
      <div className="fidelity-body">
        <div>
          <strong>{t('fidelity.method')}</strong>
          <span>{fidelity.method}</span>
        </div>
        <div>
          <strong>{t('fidelity.validRegime')}</strong>
          <span>{fidelity.regime}</span>
        </div>
        {fidelity.assumptions.length > 0 && (
          <div>
            <strong>{t('fidelity.assumptions')}</strong>
            <ul>
              {fidelity.assumptions.map((a, i) => (
                <li key={i}>{a}</li>
              ))}
            </ul>
          </div>
        )}
        {fidelity.limitations.length > 0 && (
          <div>
            <strong>{t('fidelity.limitations')}</strong>
            <ul>
              {fidelity.limitations.map((lim, i) => (
                <li key={i}>{lim}</li>
              ))}
            </ul>
          </div>
        )}
        {fidelity.reference && (
          <div className="fidelity-ref">
            {t('fidelity.reference')}
            {fidelity.reference}
          </div>
        )}
      </div>
    </details>
  )
}
