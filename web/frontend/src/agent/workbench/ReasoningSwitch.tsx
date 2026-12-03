import { REASONING_EFFORTS, useReasoning, type ReasoningEffort } from './reasoning'

const labels: Record<ReasoningEffort, [string, string]> = {
  none: ['极速', 'Fast'],
  low: ['标准', 'Standard'],
  medium: ['深度', 'Deep'],
}

export function ReasoningSwitch({ l, compact = false }: { l: (cn: string, en: string) => string; compact?: boolean }) {
  const effort = useReasoning(state => state.effort)
  const setEffort = useReasoning(state => state.setEffort)
  if (compact) return <select className="wb-reasoning-select" value={effort}
    aria-label={l('下一轮思考深度', 'Reasoning depth for the next turn')}
    onChange={event => setEffort(event.target.value as ReasoningEffort)}>
    {REASONING_EFFORTS.map(value => <option key={value} value={value}>{l(...labels[value])}</option>)}
  </select>
  return <div className="wb-reasoning-switch" role="group" aria-label={l('下一轮思考深度', 'Reasoning depth for the next turn')}>
    {REASONING_EFFORTS.map(value => <button key={value} type="button" aria-pressed={value === effort}
      data-effort={value} title={value === 'none' ? l('无思考', 'No reasoning') : undefined}
      onClick={() => setEffort(value)}>{l(...labels[value])}</button>)}
  </div>
}
