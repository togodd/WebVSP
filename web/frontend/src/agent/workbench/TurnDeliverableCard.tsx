import { useState } from 'react'
import { agentBase } from '../api'
import { useCandidateApply } from '../candidateApply'
import { CandidateActions } from '../CandidateActions'
import { useLocale } from '../../i18n'
import { readTextPreview } from '../../api/workspaceFiles'
import { MarkdownPreviewModal } from '../../components/MarkdownViewer'
import { CadIcon } from '../../components/CadIcon'
import { DesignSummary } from './DesignSummary'
import { EngineeringEvidence } from './EngineeringEvidence'
import { deliverableKpis, type DeliveredPythonScript, type SavedWorkspaceFile, type TurnDeliverable } from './delivery'
import { loadArtifact, previewCandidate } from './candidatePreview'
import { receiptProducts, type AnalysisProduct } from './analysisViews'
import { aeroProducts, openAeroProduct } from './aeroViewer'
import { convergenceLabel, STANDARD_MAX_LOG10_RESIDUAL } from './convergence'
import { useWorkspaceFiles } from '../../workspace/store'
import { useCandidateView } from '../candidateView'
import { useConsole } from '../../console/consoleStore'
import { saveWorkspaceCopy } from '../../api/wasmEngine'

type Action = 'compare' | 'cp' | 'download' | 'open' | 'preview' | 'script'
const EXPORT_FORMAT = /\.(?:stl|svg|bem|vsp3|csv|md|markdown|obj|step|stp|iges|igs|dxf|tri|dat|msh)$/i

export function TurnDeliverableCard({ deliverable, projectId, onWorkspace }: {
  deliverable: TurnDeliverable
  projectId: string
  onWorkspace?: () => void
}) {
  const zh = useLocale(state => state.locale) === 'zh'
  const l = (cn: string, en: string) => zh ? cn : en
  const [busy, setBusy] = useState<Action | null>(null)
  const [message, setMessage] = useState('')
  const [reportPreview, setReportPreview] = useState<{ name: string; body: string; truncated?: boolean }>()
  const [failure, setFailure] = useState('')
  const candidate = typeof deliverable.payload.candidate_ref === 'string' ? deliverable.payload.candidate_ref : undefined
  const digest = typeof deliverable.payload.snapshot_sha256 === 'string' ? deliverable.payload.snapshot_sha256 : undefined
  const downloads = receiptProducts(deliverable.payload).filter(product => EXPORT_FORMAT.test(product.name))
  const aero = aeroProducts(deliverable.payload)
  const kpis = deliverableKpis(deliverable.payload)
  const nativeKpis = kpis.native.filter((kpi) => kpi.value !== '—')
  const flightKpis = kpis.flight.filter((kpi) => kpi.value !== '—')
  const fileName = typeof deliverable.payload.file_name === 'string'
    ? deliverable.payload.file_name : candidate ? 'candidate.vsp3' : 'engineering-evidence'
  const shortHash = digest?.slice(0, 6) ?? 'native'
  const lengthUnit = typeof deliverable.payload.length_unit === 'string' ? deliverable.payload.length_unit : 'native'
  if (candidate && !downloads.some(file => file.artifact_ref === candidate)) {
    downloads.unshift({ artifact_ref: candidate, name: fileName })
  }

  const artifactUrl = (ref: string) =>
    `${agentBase()}/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(ref)}/raw`

  async function scriptAction(script: DeliveredPythonScript, save: boolean) {
    setBusy('script'); setFailure(''); setMessage('')
    try {
      const response = await fetch(artifactUrl(script.ref), { cache: 'no-store', redirect: 'error' })
      if (!response.ok) throw new Error(`Python evidence HTTP ${response.status}`)
      const evidence = await response.json()
      const unavailable = l('此制品中没有与候选匹配的原始 Python 脚本。', 'This artifact has no original Python script for the candidate.')
      if (evidence?.candidate_ref !== script.candidateRef) throw new Error(unavailable)
      let { code } = evidence
      let { label } = script
      if (code === undefined) {
        const candidate = await loadArtifact(projectId, script.candidateRef, 'design_candidate_vsp3')
        if (candidate.digest !== script.candidateSha || candidate.metadata.source !== 'isolated_python') {
          throw new Error(unavailable)
        }
        code = candidate.metadata.code
        if (typeof candidate.metadata.label === 'string') label = candidate.metadata.label
      }
      if (typeof code !== 'string' || !code.trim() || code.length > 128_000) throw new Error(unavailable)
      if (save) {
        const path = await saveWorkspaceCopy(new TextEncoder().encode(code), label, 'py')
        setMessage(l(`脚本已保存到 ${path}`, `Saved script to ${path}`))
        void useWorkspaceFiles.getState().refresh(true).catch(() => {})
      } else useConsole.getState().requestScript(code)
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
    } finally { setBusy(null) }
  }

  const previewReport = async (name: string, read: () => Promise<{ body: string; truncated?: boolean }>) => {
    setBusy('preview')
    setFailure('')
    try {
      setReportPreview({ name, ...await read() })
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
    } finally {
      setBusy(null)
    }
  }

  const download = async (product: AnalysisProduct) => {
    setBusy('download'); setFailure('')
    try {
      const response = await fetch(artifactUrl(product.artifact_ref), { cache: 'no-store', redirect: 'error' })
      if (!response.ok) throw new Error(`Artifact HTTP ${response.status}`)
      const blobUrl = URL.createObjectURL(await response.blob())
      try {
        const link = document.createElement('a')
        link.href = blobUrl
        link.download = product.name
        link.click()
      } finally {
        window.setTimeout(() => URL.revokeObjectURL(blobUrl), 1000)
      }
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
    } finally { setBusy(null) }
  }

  const compare = async () => {
    if (!candidate) return
    setBusy('compare'); setFailure(''); setMessage('')
    try {
      await previewCandidate(projectId, candidate)
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
    } finally { setBusy(null) }
  }

  const workspaceFileAction = async (file: SavedWorkspaceFile, action: 'open' | 'download') => {
    if (action === 'open' && !window.confirm(l(
      `打开 ${file.path}？当前模型未保存的改动会丢失。`,
      `Open ${file.path}? Unsaved changes to the current model will be lost.`,
    ))) return
    setBusy(action); setFailure(''); setMessage('')
    try {
      if (action === 'open') {
        const { openWorkspaceModel } = await import('../../api/openWorkspaceModel')
        await openWorkspaceModel(file.path)
        useCandidateView.getState().clear()
        useCandidateApply.getState().clearUndo()
        setMessage(l(`已打开 ${file.path}`, `Opened ${file.path}`))
      } else {
        const { downloadEngineFile } = await import('../../api/wasmEngine')
        await downloadEngineFile(file.path, file.path.split('/').pop())
      }
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
    } finally { setBusy(null) }
  }

  const openCp = async (files: (typeof aero)[number]) => {
    setBusy('cp'); setFailure('')
    try {
      await openAeroProduct(projectId, files)
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
    } finally { setBusy(null) }
  }

  return <section className="wb-deliverable" data-testid="turn-deliverable" aria-label={l('本轮工程交付', 'Engineering deliverable')}>
    <header className="wb-deliverable-head">
      <div className="wb-deliverable-title">
        <b>{l('工程交付', 'Engineering deliverable')} · {fileName}</b>
        <span className="wb-deliverable-hash">#{shortHash}</span>
      </div>
      <span className={`wb-convergence g-${deliverable.convergence ?? 'unknown'}`}
        title={deliverable.residual === undefined ? undefined : l(
          `最差 log10(MaxResidual) = ${deliverable.residual}，标准门槛 ≤ ${STANDARD_MAX_LOG10_RESIDUAL}`,
          `Worst log10(MaxResidual) = ${deliverable.residual}. Standard gate ≤ ${STANDARD_MAX_LOG10_RESIDUAL}`)}>
        {convergenceLabel(deliverable.convergence, zh)}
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
        <CadIcon name="cube" />{busy === 'compare' ? l('准备中…', 'Preparing…') : l('3D 叠加对比', '3D compare')}
      </button>}
      {aero.map((files, index) => <button type="button" className="wb-dc-btn" key={files.product.artifact_ref}
        data-testid="delivery-adb" disabled={busy !== null} onClick={() => void openCp(files)}>
        <CadIcon name="wake" />{l('3D 结果', '3D results')}{aero.length > 1 ? ` · ${files.label ?? index + 1}` : ''}
      </button>)}
      {candidate && <CandidateActions projectId={projectId} candidateRef={candidate} label={fileName}
        mode={deliverable.payload.apply_mode === 'patch_edit' ? 'patch_edit' : 'full_model'} />}
    </div>
    {(deliverable.pythonScripts ?? []).map(script => <div key={script.ref} className="wb-dc-actions">
      <button type="button" className="wb-dc-btn" data-testid="delivery-python-open" disabled={busy !== null}
        onClick={() => void scriptAction(script, false)}>{l('在 Python 控制台打开', 'Open in Python Console')}
        {deliverable.pythonScripts.length > 1 && ` · ${script.label}`}</button>
      <button type="button" className="wb-dc-btn" data-testid="delivery-python-save" disabled={busy !== null}
        onClick={() => void scriptAction(script, true)}>{l('保存脚本到 /work', 'Save script to /work')}</button>
    </div>)}
    {downloads.length > 0 && <div className="wb-dc-actions" aria-label={l('导出文件', 'Exported files')}>
      {downloads.map(product => <span className="wb-report-actions" key={product.artifact_ref}>
        <button type="button" className="wb-dc-btn ghost" data-testid="delivery-export" disabled={busy !== null}
          title={product.name} onClick={() => void download(product)}>
          <CadIcon name="download" />{product.name}
        </button>
        {/\.(?:md|markdown)$/i.test(product.name) && <button type="button" data-testid="delivery-preview"
          className="wb-dc-btn ghost" disabled={busy !== null} onClick={() => void previewReport(product.name, async () => {
            const response = await fetch(artifactUrl(product.artifact_ref), { cache: 'no-store', redirect: 'error' })
            if (!response.ok) throw new Error(`Artifact HTTP ${response.status}`)
            return { body: await response.text() }
          })}>{l('预览', 'Preview')}</button>}
      </span>)}
    </div>}
    {deliverable.savedFiles.length > 0 && <ul className="wb-saved-files" aria-label={l('已保存文件', 'Saved files')}>
      {deliverable.savedFiles.map(file => <li key={file.path}>
        <code>{file.path}</code>{file.sha256 && <span className="wb-deliverable-hash" title={file.sha256}>SHA-256 {file.sha256.slice(0, 8)}</span>}
        {/\.vsp3$/i.test(file.path) && <button type="button" className="wb-dc-btn ghost" disabled={busy !== null}
          onClick={() => void workspaceFileAction(file, 'open')}>
          {l('在实时模型中打开', 'Open as live model')}
        </button>}
        {/\.(?:md|markdown)$/i.test(file.path) && <button type="button" className="wb-dc-btn ghost"
          disabled={busy !== null} onClick={() => void previewReport(file.path.split('/').at(-1) ?? file.path, async () => {
            const { text, truncated } = await readTextPreview(file.path)
            return { body: text, truncated }
          })}>{l('预览', 'Preview')}</button>}
        {onWorkspace && <button type="button" className="wb-dc-btn ghost" onClick={() => {
          onWorkspace()
          void useWorkspaceFiles.getState().locate(file.path)
        }}>{l('在工作区定位', 'Locate in Workspace')}</button>}
        <button type="button" className="wb-dc-btn ghost" disabled={busy !== null}
          onClick={() => void workspaceFileAction(file, 'download')}>
          {l('下载文件', 'Download file')}
        </button>
      </li>)}
    </ul>}
    {reportPreview && <MarkdownPreviewModal title={reportPreview.name} content={reportPreview.body}
      subtitle={reportPreview.truncated ? l('预览前 64 KB', 'First 64 KB') : undefined} onClose={() => setReportPreview(undefined)} />}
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
    {deliverable.comparisonNote && <p className="wb-note">{deliverable.comparisonNote}</p>}
    {(message || failure) && <p className={failure ? 'wb-error' : 'wb-note'} role={failure ? 'alert' : 'status'}>{failure || message}</p>}
  </section>
}
