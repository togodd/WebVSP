import { useEffect, useState } from 'react'
import { useLocale } from '../i18n'
import { useStore } from '../store'
import { useAgentLauncher } from '../agent/workbench/launcher'
import { readGeometryDimensions } from '../agent/workbench/browserContext'
import { selectionMetrics, symmetryCopies } from './selectionHud'

export function SelectionHud() {
  const zh = useLocale(state => state.locale) === 'zh'
  const l = (cn: string, en: string) => zh ? cn : en
  const selected = useStore(state => state.tree?.geoms.find(geom => geom.id === state.selectedId) ?? null)
  const valuesRev = useStore(state => state.valuesRev)
  const epoch = useStore(state => state.tree?.modelEpoch ?? '')
  const [dimensions, setDimensions] = useState<Record<string, number>>({})
  useEffect(() => {
    if (!selected) { setDimensions({}); return }
    let cancelled = false
    setDimensions({})
    void readGeometryDimensions(selected.id, valuesRev, epoch).then((next) => {
      if (!cancelled) setDimensions(next)
    })
    return () => { cancelled = true }
  }, [selected?.id, valuesRev, epoch])
  if (!selected) return null
  const copies = symmetryCopies(dimensions)
  return <aside className="viewport-selection-hud" data-testid="selection-hud" aria-label={l('当前选中部件', 'Selected component')}>
    <div className="selection-hud-head">
      <span className="selection-hud-dot" aria-hidden="true" />
      <div>
        <b>{selected.name}</b>
        <span>{selected.type}{copies ? l(` · ×${copies}`, ` · ×${copies}`) : ''}</span>
      </div>
    </div>
    <dl className="selection-hud-metrics">{selectionMetrics(selected.type, dimensions, l).map(metric =>
      <div key={metric.label}><dt>{metric.label}</dt><dd>{metric.value}</dd></div>)}</dl>
    <button type="button" className="selection-hud-ai" data-testid="selection-hud-ai"
      onClick={() => useAgentLauncher.getState().launch(zh
        ? `请诊断并优化当前选中的部件「${selected.name}」（${selected.type}）：先读取实际几何、参数和参考量，做隔离对比，不要直接修改实时模型。`
        : `Diagnose and optimize the selected "${selected.name}" (${selected.type}). Read actual geometry, parameters and references, compare in isolation, and do not modify the live model directly.`)}>
      <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M10 2.5v3M10 14.5v3M2.5 10h3M14.5 10h3M4.7 4.7l2.1 2.1M13.2 13.2l2.1 2.1M15.3 4.7l-2.1 2.1M6.8 13.2l-2.1 2.1" /><circle cx="10" cy="10" r="2.5" /></svg>
      {l('AI 诊断 / 优化此部件', 'Diagnose / optimize this part')}
    </button>
  </aside>
}
