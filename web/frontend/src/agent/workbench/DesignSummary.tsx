import { useState } from 'react'
import { useLocale } from '../../i18n'
import { useStore } from '../../store'
import { record } from './engineeringPlots'
import { engineeringMetrics } from './engineeringMetrics'
import { EngineeringEvidence } from './EngineeringEvidence'
import { previewCandidate } from './candidatePreview'
import { useCandidateView } from '../candidateView'
import { openNativeGeomEditor } from '../engine/focusEditor'
import { agentBase } from '../api'

/** Show only measured receipt values; absent measurements stay absent. */
export function DesignSummary({ data, projectId, embedded = false, showMetrics = true,
  showActions = true, showEvidence = true }: {
  data: Record<string, unknown>
  projectId: string
  embedded?: boolean
  showMetrics?: boolean
  showActions?: boolean
  showEvidence?: boolean
}) {
  const [busy, setBusy] = useState(false), [error, setError] = useState('')
  const zh = useLocale(state => state.locale) === 'zh'
  const l = (cn: string, en: string) => zh ? cn : en
  const model = record(data.model_summary), wing = record(model.wing), digest = record(data.digest)
  const highlighted = useCandidateView(state => state.highlightGeomId)
  const liveSelected = useStore(state => state.selectedId)
  const metrics = showMetrics ? engineeringMetrics(data).slice(0, 8) : []
  const unit = typeof data.length_unit === 'string' ? data.length_unit : 'native'
  if (showMetrics) for (const [key, value] of [[l('翼展', 'Span') + ` (${unit})`, wing.span],
    [l('面积', 'Area') + ` (${unit}²)`, wing.area], ['AR', wing.ar],
    ['MAC' + ` (${unit})`, wing.mac]] as const) {
    if (typeof value === 'number' && Number.isFinite(value)) metrics.push({ key, value, context: 'native geometry readback' })
  }
  const candidate = typeof data.candidate_ref === 'string' ? data.candidate_ref : undefined
  const modelGeoms = Array.isArray(model.geometries) ? model.geometries.map(record) : []
  const changedGeoms: Record<string, unknown>[] = Array.isArray(data.readback)
    ? [...new Map(
        data.readback.map(record)
          .filter(row => typeof row.geometry_id === 'string' && row.geometry_id)
          .map(row => [String(row.geometry_id), { id: String(row.geometry_id), name: String(row.geometry_name || row.geometry_id) } as Record<string, unknown>] as const),
      ).values()]
    : []
  const geometry = modelGeoms.length > 0 ? modelGeoms : changedGeoms
  const hasEvidence = data.view_image || Array.isArray(data.products) && data.products.length || Array.isArray(data.batch) && data.batch.length || metrics.length || Object.keys(digest).length || geometry.length > 0
  if (!candidate && !hasEvidence) return null
  async function preview(focusId?: string) {
    if (!candidate) return
    setBusy(true); setError('')
    try {
      await previewCandidate(projectId, candidate)
      if (focusId && useCandidateView.getState().focusGeom(focusId)) useStore.getState().refitAll()
    } catch (caught) { setError(String(caught instanceof Error ? caught.message : caught)) }
    finally { setBusy(false) }
  }
  async function inspectGeom(id: string) {
    const live = useStore.getState().geomsById[id]
    if (live) {
      setBusy(true); setError('')
      try {
        await openNativeGeomEditor(id)
        useStore.getState().requestView('center')
      } catch (caught) {
        setError(String(caught instanceof Error ? caught.message : caught))
      } finally {
        setBusy(false)
      }
      if (useCandidateView.getState().focusGeom(id)) useStore.getState().refitAll()
      return
    }
    if (useCandidateView.getState().focusGeom(id)) {
      useStore.getState().refitAll()
      return
    }
    if (candidate) { void preview(id) }
  }
  return <section className={`wb-design-summary${embedded ? ' is-embedded' : ''}`} aria-label={l('工程结果', 'Engineering result')}>
    {!embedded && <b>{l('工程结果', 'Engineering result')}</b>}
    {metrics.length > 0 && <dl className="wb-metrics">{metrics.map((metric, i) => <div key={metric.key+i} title={metric.context}>
      <dt>{metricLabel(metric.key, l)}</dt><dd>{metric.value.toPrecision(4)}</dd>
    </div>)}</dl>}
    {geometry.length > 0 && <div className="wb-part-chips">{geometry.map(geom => {
      const id = String(geom.id), live = useStore.getState().geomsById[id]
      return <button type="button" className={`wb-part-chip${highlighted === id || liveSelected === id ? ' is-focused' : ''}`}
        key={id} data-testid="focus-geom-editor" data-geom-id={id}
        disabled={(!live && !candidate) || busy} aria-pressed={highlighted === id || liveSelected === id}
        title={live ? l('在实时模型中选中并打开原生 FLTK 参数编辑器', 'Select in live model and open native FLTK parameter editor')
          : l('在候选/叠加视图中高亮并聚焦此部件', 'Highlight and focus this part in candidate/overlay view')}
        onClick={() => void inspectGeom(id)}>{String(geom.name)}
        {typeof geom.instances === 'number' ? <small>×{geom.instances}</small> : null}</button>
    })}</div>}
    {showActions && candidate && <div className="wb-summary-actions">
      <button type="button" className="wb-link" disabled={busy} onClick={() => void preview()}>
        {busy ? l('准备预览…', 'Preparing preview…') : l('在 3D 视口对比', 'Compare in 3D viewport')}
      </button>
      <a className="wb-link" href={`${agentBase()}/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(candidate)}/raw`} download="candidate.vsp3">{l('下载 .vsp3', 'Download .vsp3')}</a>
    </div>}
    {showEvidence && <EngineeringEvidence data={data} projectId={projectId} />}
    {error && <p role="alert">{error}</p>}
  </section>
}

function metricLabel(key: string, l: (cn: string, en: string) => string) {
  const names: Record<string, [string, string]> = {
    cl: ['CL', 'CL'], cd: ['CD', 'CD'], cmy: ['Cm', 'Cm'], ld: ['L/D', 'L/D'],
    CL_Alpha: ['CLα', 'CLα'], CMy_Alpha: ['Cmα', 'Cmα'], X_np: ['中性点', 'Neutral point'],
    Cn_Beta: ['Cnβ', 'Cnβ'], Cl_Beta: ['Clβ', 'Clβ'],
  }
  return key.replace(/\b(cl|cd|cmy|ld|CL_Alpha|CMy_Alpha|X_np|Cn_Beta|Cl_Beta)\b/g,
    name => l(...(names[name] ?? [name, name])))
}
