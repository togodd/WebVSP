import { useLocale } from '../../i18n'
import { selectionMetrics } from '../../viewport/selectionHud'
import { useSelectedGeometry } from './useSelectedGeometry'

export function LiveContextStrip({ onMention }: { onMention: (name: string) => void }) {
  const zh = useLocale(state => state.locale) === 'zh'
  const l = (cn: string, en: string) => zh ? cn : en
  const { selected, dimensions } = useSelectedGeometry()
  if (!selected) return null
  const metrics = selectionMetrics(selected.type, dimensions, l)
  return <div className="wb-live-context" data-testid="live-context-strip">
    <span>{l('当前选区', 'Selected')}</span>
    <b>{selected.name}</b>
    <code>{metrics.map(metric => `${metric.label} ${metric.value}`).join(' · ')}</code>
    <button type="button" className="wb-live-context-mention" onClick={() => onMention(selected.name)}>
      {l('提及当前部件', 'Mention selected part')}
    </button>
  </div>
}
