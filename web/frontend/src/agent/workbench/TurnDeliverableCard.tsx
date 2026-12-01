import { useState } from 'react'
import { agentBase } from '../api'
import { applyCandidateToLive, undoCandidateApply, useCandidateApply } from '../candidateApply'
import { useCandidateView } from '../candidateView'
import { useLocale } from '../../i18n'
import { useStore } from '../../store'
import { DesignSummary } from './DesignSummary'
import { EngineeringEvidence } from './EngineeringEvidence'
import { deliverableKpis, type TurnDeliverable } from './delivery'
import { previewCandidate } from './candidatePreview'
import { record } from './analysisViews'
import { firstAeroProduct, openAeroProduct } from './aeroViewer'

type Action = 'compare' | 'cp' | 'apply' | 'undo'
type IconName = 'layers' | 'wake' | 'check' | 'undo' | 'download'

const gradeLabel = (grade: TurnDeliverable['convergence'], zh: boolean) => {
  if (grade === 'tight') return zh ? '严格收敛' : 'Tight'
  if (grade === 'standard') return zh ? '标准收敛' : 'Standard'
  if (grade === 'coarse') return zh ? '概念级收敛' : 'Concept'
  if (grade === 'diverged') return zh ? '未收敛' : 'Not converged'
  return zh ? '未记录残差' : 'Residual not recorded'
}

function ActionIcon({ name }: { name: IconName }) {
  const paths: Record<IconName, string> = {
    layers: 'M8 2l5.5 3v6L8 14l-5.5-3V5L8 2zM2.5 5L8 8l5.5-3M8 8v6',
    wake: 'M2 10c2-4 4-4 6 0s4 4 6 0M2 6c2-3 4-3 6 0s4 3 6 0',
    check: 'M3.5 8.5l3 3 6-6.5',
    undo: 'M4 6h6a3.5 3.5 0 110 7H7M4 6l2.5-2.5M4 6l2.5 2.5',
    download: 'M8 2.5v7.5m0 0L5 7m3 3l3-3M3 13h10',
  }
  return <svg viewBox="0 0 16 16" aria-hidden="true"><path d={paths[name]} /></svg>
}

export function TurnDeliverableCard({ deliverable, projectId }: {
  deliverable: TurnDeliverable
  projectId: string
}) {
  const zh = useLocale(state => state.locale) === 'zh'
  const l = (cn: string, en: string) => zh ? cn : en
  const undo = useCandidateApply(state => state.undo)
  const [busy, setBusy] = useState<Action | null>(null)
  const [message, setMessage] = useState('')
  const [failure, setFailure] = useState('')
  const candidate = typeof deliverable.payload.candidate_ref === 'string' ? deliverable.payload.candidate_ref : undefined
  const digest = typeof deliverable.payload.snapshot_sha256 === 'string' ? deliverable.payload.snapshot_sha256 : undefined
  const products = Array.isArray(deliverable.payload.products) ? deliverable.payload.products.map(record) : []
  const downloads = products.flatMap((product) =>
    typeof product.artifact_ref === 'string' && typeof product.name === 'string'
      ? [{ artifact_ref: product.artifact_ref, name: product.name }]
      : [])
  const stl = downloads.find((product) => product.name.endsWith('.stl'))
  const aero = firstAeroProduct(deliverable.payload)
  const kpis = deliverableKpis(deliverable.payload)
  const nativeKpis = kpis.native.filter((kpi) => kpi.value !== '—')
  const flightKpis = kpis.flight.filter((kpi) => kpi.value !== '—')
  const fileName = typeof deliverable.payload.file_name === 'string'
    ? deliverable.payload.file_name : candidate ? 'candidate.vsp3' : 'engineering-evidence'
  const shortHash = digest?.slice(0, 6) ?? 'native'
  const lengthUnit = typeof deliverable.payload.length_unit === 'string' ? deliverable.payload.length_unit : 'native'

  const compare = async () => {
    if (!candidate) return
    setBusy('compare'); setFailure(''); setMessage('')
    try {
      await previewCandidate(projectId, candidate)
      useCandidateView.getState().setMode('overlay')
      useStore.getState().refitAll()
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
    } finally { setBusy(null) }
  }

  const openCp = async () => {
    if (!aero) return
    setBusy('cp'); setFailure('')
    try {
      await openAeroProduct(projectId, aero, downloads)
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
    } finally { setBusy(null) }
  }

  const apply = async () => {
    if (!candidate || !window.confirm(l(
      '把候选应用到当前实时模型？当前模型会保留为字节级撤回快照。',
      'Apply this candidate to the live model? The current model will be retained as a byte-exact undo snapshot.'))) return
    setBusy('apply'); setFailure(''); setMessage('')
    try {
      await previewCandidate(projectId, candidate)
      const result = await applyCandidateToLive()
      if (result.ok) setMessage(l('已应用到实时模型，可原位撤回。', 'Applied to the live model; undo is available here.'))
      else setFailure(result.message)
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
    } finally { setBusy(null) }
  }

  const undoApply = async () => {
    if (!window.confirm(l(
      '撤回会恢复应用前的模型；应用后手动修改将丢失。继续？',
      'Undo restores the pre-apply model and discards manual edits made after applying. Continue?'))) return
    setBusy('undo'); setFailure(''); setMessage('')
    try {
      const result = await undoCandidateApply()
      if (result.ok) setMessage(l('已恢复应用前模型。', 'Restored the pre-apply model.'))
      else setFailure(result.message)
    } finally { setBusy(null) }
  }

  return <section className="wb-deliverable" data-testid="turn-deliverable" aria-label={l('本轮工程交付', 'Engineering deliverable')}>
    <header className="wb-deliverable-head">
      <div className="wb-deliverable-title">
        <b>{l('工程交付', 'Engineering deliverable')} · {fileName}</b>
        <span className="wb-deliverable-hash">#{shortHash}</span>
      </div>
      <span className={`wb-convergence g-${deliverable.convergence ?? 'unknown'}`}
        title={deliverable.residual === undefined ? undefined : `log10(MaxResidual) = ${deliverable.residual}`}>
        {gradeLabel(deliverable.convergence, zh)}
        {deliverable.residual !== undefined && <small>{deliverable.residual.toFixed(2)}</small>}
      </span>
      <p className="wb-deliverable-sub">
        {l(`${deliverable.toolCount} 个有效回执 · ${deliverable.analysisCount} 项分析`,
          `${deliverable.toolCount} successful receipts · ${deliverable.analysisCount} analyses`)}
        {' · '}{lengthUnit}
      </p>
    </header>
    <div className="wb-dc-actions" data-testid="delivery-actions">
      {candidate && <button type="button" className="wb-dc-btn" disabled={busy !== null} onClick={() => void compare()}>
        <ActionIcon name="layers" />{busy === 'compare' ? l('准备中…', 'Preparing…') : l('3D 叠加对比', '3D compare')}
      </button>}
      {aero && <button type="button" className="wb-dc-btn" disabled={busy !== null} onClick={() => void openCp()}>
        <ActionIcon name="wake" />{busy === 'cp' ? l('加载中…', 'Loading…') : l('3D Cp / 尾涡', '3D Cp / wake')}
      </button>}
      {candidate && !undo && <button type="button" className="wb-dc-btn primary" data-testid="delivery-apply"
        disabled={busy !== null} onClick={() => void apply()}>
        <ActionIcon name="check" />{busy === 'apply' ? l('应用中…', 'Applying…') : l('应用到当前模型', 'Apply to live model')}
      </button>}
      {undo && <button type="button" className="wb-dc-btn undo" data-testid="delivery-undo"
        disabled={busy !== null} onClick={() => void undoApply()}>
        <ActionIcon name="undo" />{busy === 'undo' ? l('撤回中…', 'Undoing…') : l('撤回本次应用', 'Undo apply')}
      </button>}
      {candidate && <a className="wb-dc-btn ghost" href={`${agentBase()}/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(candidate)}/raw`}
        download={fileName}><ActionIcon name="download" />.vsp3</a>}
      {stl && <a className="wb-dc-btn ghost" href={`${agentBase()}/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(stl.artifact_ref)}/raw`}
        download={stl.name}><ActionIcon name="download" />.stl</a>}
    </div>
    <div className="wb-kpi-section" data-testid="delivery-kpis">
      {nativeKpis.length > 0 && <>
        <div className="wb-kpi-head"><span>{l('原生几何与质量回读', 'Native geometry and mass')}</span><span>CompGeom + WingGeom</span></div>
        <dl className="wb-kpi-grid">{nativeKpis.map((kpi, index) => <div className={`wb-kpi-tile${kpi.tone ? ` is-${kpi.tone}` : ''}`} key={`${kpi.label}-${index}`}>
          <dt>{kpi.label}</dt><dd>{kpi.value}{kpi.unit && <small>{kpi.unit}</small>}{kpi.note && <small>{kpi.note}</small>}</dd>
        </div>)}</dl>
      </>}
      {flightKpis.length > 0 && <>
        <div className="wb-kpi-head"><span>{l('气动、操稳与配平关键点', 'Aerodynamics, stability and trim')}</span><span>{kpis.conditions}</span></div>
        <dl className="wb-kpi-grid">{flightKpis.map((kpi, index) => <div className={`wb-kpi-tile${kpi.tone ? ` is-${kpi.tone}` : ''}`} key={`${kpi.label}-${index}`}>
          <dt>{kpi.label}</dt><dd>{kpi.value}{kpi.unit && <small>{kpi.unit}</small>}{kpi.note && <small>{kpi.note}</small>}</dd>
        </div>)}</dl>
      </>}
    </div>
    <DesignSummary data={deliverable.payload} projectId={projectId} embedded
      showMetrics={false} showActions={false} showEvidence={false} />
    <div className="wb-evidence-box">
      <EngineeringEvidence data={deliverable.payload} projectId={projectId} showViewerButtons={false} />
    </div>
    {deliverable.comparison.length > 0 && <div className="wb-diff-box">
      <div className="wb-diff-head">
        <b>{l('同参考量改型对照', 'Matched-reference comparison')}</b>
        <span>{kpis.conditions}</span>
      </div>
      <table className="wb-diff-table">
        <thead><tr><th>{l('工程指标', 'Metric')}</th><th>{l('基线', 'Base')}</th><th>{l('候选', 'Candidate')}</th><th>Δ</th></tr></thead>
        <tbody>{deliverable.comparison.slice(0, 12).map(row => {
          const delta = row.delta ?? (row.base !== undefined && row.candidate !== undefined ? row.candidate - row.base : undefined)
          const cautious = /(?:cd|cmy|drag|moment)/i.test(row.key)
          return <tr key={row.key}><td>{row.key}</td><td>{row.base?.toPrecision(5) ?? '—'}</td>
            <td>{row.candidate?.toPrecision(5) ?? '—'}</td>
            <td>{row.comparable && delta !== undefined ? <span className={`wb-delta-pill ${cautious ? 'warn' : 'pos'}`}>
              {delta >= 0 ? '+' : ''}{delta.toPrecision(4)}</span> : <span className="wb-note">{l('不可比较', 'Not comparable')}</span>}</td>
          </tr>
        })}</tbody>
      </table>
    </div>}
    {(message || failure) && <p className={failure ? 'wb-error' : 'wb-note'} role={failure ? 'alert' : 'status'}>{failure || message}</p>}
  </section>
}
