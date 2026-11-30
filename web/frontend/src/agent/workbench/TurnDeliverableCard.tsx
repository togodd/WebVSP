import { useState } from 'react'
import { agentBase } from '../api'
import { applyCandidateToLive, undoCandidateApply, useCandidateApply } from '../candidateApply'
import { useLocale } from '../../i18n'
import { DesignSummary } from './DesignSummary'
import type { TurnDeliverable } from './delivery'
import { previewCandidate } from './candidatePreview'
import { record } from './analysisViews'

const gradeLabel = (grade: TurnDeliverable['convergence'], zh: boolean) => {
  if (grade === 'tight') return zh ? '严格收敛' : 'Tight'
  if (grade === 'standard') return zh ? '标准收敛' : 'Standard'
  if (grade === 'coarse') return zh ? '概念级收敛' : 'Concept'
  if (grade === 'diverged') return zh ? '未收敛' : 'Not converged'
  return zh ? '未记录残差' : 'Residual not recorded'
}

export function TurnDeliverableCard({ deliverable, projectId }: {
  deliverable: TurnDeliverable
  projectId: string
}) {
  const zh = useLocale(state => state.locale) === 'zh'
  const l = (cn: string, en: string) => zh ? cn : en
  const undo = useCandidateApply(state => state.undo)
  const [busy, setBusy] = useState<'apply' | 'undo' | null>(null)
  const [message, setMessage] = useState('')
  const [failure, setFailure] = useState('')
  const candidate = typeof deliverable.payload.candidate_ref === 'string' ? deliverable.payload.candidate_ref : undefined
  const digest = typeof deliverable.payload.snapshot_sha256 === 'string' ? deliverable.payload.snapshot_sha256 : undefined
  const products = Array.isArray(deliverable.payload.products) ? deliverable.payload.products.map(record) : []
  const downloads = products.flatMap((product) =>
    typeof product.artifact_ref === 'string' && typeof product.name === 'string'
      ? [{ artifact_ref: product.artifact_ref, name: product.name }]
      : [])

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
      <div>
        <b>{l('工程交付', 'Engineering deliverable')}</b>
        <span>{l(`${deliverable.toolCount} 个有效回执`, `${deliverable.toolCount} successful receipts`)}
          {deliverable.analysisCount > 0 ? l(` · ${deliverable.analysisCount} 项分析`, ` · ${deliverable.analysisCount} analyses`) : ''}</span>
      </div>
      <span className={`wb-convergence g-${deliverable.convergence ?? 'unknown'}`}
        title={deliverable.residual === undefined ? undefined : `log10(MaxResidual) = ${deliverable.residual}`}>
        {gradeLabel(deliverable.convergence, zh)}
        {deliverable.residual !== undefined && <small>{deliverable.residual.toFixed(2)}</small>}
      </span>
    </header>
    <DesignSummary data={deliverable.payload} projectId={projectId} embedded />
    {deliverable.comparison.length > 0 && <div className="wb-deliverable-comparison">
      <b>{l('同参考量改型对照', 'Matched-reference comparison')}</b>
      <table>
        <thead><tr><th>{l('指标', 'Metric')}</th><th>{l('基线', 'Base')}</th><th>{l('候选', 'Candidate')}</th><th>Δ</th></tr></thead>
        <tbody>{deliverable.comparison.slice(0, 12).map(row => <tr key={row.key}>
          <td>{row.key}</td><td>{row.base?.toPrecision(5) ?? '—'}</td><td>{row.candidate?.toPrecision(5) ?? '—'}</td>
          <td>{row.comparable ? row.delta?.toPrecision(4) ?? (row.base !== undefined && row.candidate !== undefined ? (row.candidate-row.base).toPrecision(4) : '—') : l('不可比较', 'Not comparable')}</td>
        </tr>)}</tbody>
      </table>
    </div>}
    <footer className="wb-deliverable-actions">
      {candidate && <button type="button" className="wb-primary" data-testid="delivery-apply"
        disabled={busy !== null || Boolean(undo && (!digest || undo.digest === digest))} onClick={() => void apply()}>
        {busy === 'apply' ? l('应用中…', 'Applying…') : l('应用到当前模型', 'Apply to live model')}
      </button>}
      {undo && <button type="button" className="wb-ghost" data-testid="delivery-undo"
        disabled={busy !== null} onClick={() => void undoApply()}>
        {busy === 'undo' ? l('撤回中…', 'Undoing…') : l('撤回本次应用', 'Undo apply')}
      </button>}
      {downloads.filter(product => product.name.endsWith('.stl')).map(product =>
        <a className="wb-link" key={product.artifact_ref}
          href={`${agentBase()}/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(product.artifact_ref)}/raw`}
          download={product.name}>{l(`下载 ${product.name}`, `Download ${product.name}`)}</a>)}
    </footer>
    {(message || failure) && <p className={failure ? 'wb-error' : 'wb-note'} role={failure ? 'alert' : 'status'}>{failure || message}</p>}
  </section>
}
