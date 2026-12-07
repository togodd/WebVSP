/**
 * D2 Physics Fidelity & Validity Boundary Disclosure Card:
 * Collapsible, calm dark-graphite strip rendered alongside every conceptual or
 * potential-flow engineering result so engineers always see solver level, valid
 * regime, key assumptions, and explicit limitations.
 */
import type { LedgerFidelity } from '../../agent/transport/ledgerClient'

const LEVEL_LABELS: Record<string, { zh: string; en: string; cls: string }> = {
  L1_Empirical: { zh: 'L1 · 经验统计', en: 'L1 · Empirical', cls: 'is-l1' },
  L2_Conceptual_Analytical: { zh: 'L2 · 概念解析', en: 'L2 · Conceptual', cls: 'is-l2' },
  L2_Neural_Surrogate: { zh: 'L2 · 代理模型', en: 'L2 · Surrogate', cls: 'is-l2' },
  L3_Inviscid_Potential: { zh: 'L3 · 无粘势流', en: 'L3 · Inviscid VLM/Panel', cls: 'is-l3' },
  L3_Linearized_4DOF: { zh: 'L3 · 线性4DOF', en: 'L3 · Linearized 4-DOF', cls: 'is-l3' },
}

export function FidelityDisclosure({
  fidelity,
  zh,
  compact = false,
}: {
  fidelity?: LedgerFidelity | null
  zh: boolean
  compact?: boolean
}) {
  if (!fidelity) return null
  const lvl = LEVEL_LABELS[fidelity.level] ?? {
    zh: fidelity.level,
    en: fidelity.level,
    cls: 'is-l2',
  }
  return (
    <details
      className={`fidelity-disclosure${compact ? ' is-compact' : ''}`}
      data-testid="fidelity-disclosure"
      data-domain={fidelity.domain}
    >
      <summary className="fidelity-summary">
        <span className={`fidelity-level ${lvl.cls}`}>{zh ? lvl.zh : lvl.en}</span>
        <span className="fidelity-title">{fidelity.title}</span>
        <span className="fidelity-hint">{zh ? '适用边界与假设 ▾' : 'Validity & Limits ▾'}</span>
      </summary>
      <div className="fidelity-body">
        <div>
          <strong>{zh ? '求解方法：' : 'Method: '}</strong>
          <span>{fidelity.method}</span>
        </div>
        <div>
          <strong>{zh ? '有效范围：' : 'Valid Regime: '}</strong>
          <span>{fidelity.regime}</span>
        </div>
        {fidelity.assumptions.length > 0 && (
          <div>
            <strong>{zh ? '核心假设：' : 'Assumptions: '}</strong>
            <ul>
              {fidelity.assumptions.map((a, i) => (
                <li key={i}>{a}</li>
              ))}
            </ul>
          </div>
        )}
        {fidelity.limitations.length > 0 && (
          <div>
            <strong>{zh ? '已知局限：' : 'Limitations: '}</strong>
            <ul>
              {fidelity.limitations.map((lim, i) => (
                <li key={i}>{lim}</li>
              ))}
            </ul>
          </div>
        )}
        {fidelity.reference && (
          <div className="fidelity-ref">
            {zh ? '参考文献：' : 'Ref: '}
            {fidelity.reference}
          </div>
        )}
      </div>
    </details>
  )
}
