import { CadIcon } from '../../components/CadIcon'
import { useEffect, useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { agentBase } from '../api'
import { useLocale } from '../../i18n'
import { engineeringPlots, type EvidencePlot } from './engineeringPlots'
import {
  analysisFacts,
  analysisReceipts,
  evidenceArtifactId,
  hydrateReceipt,
  needsEvidenceArtifact,
  record,
} from './analysisViews'
import { aeroProducts, loadAeroMetadata, openAeroProduct, type AeroBest } from './aeroViewer'

const rawUrl = (projectId: string, id: string) =>
  `${agentBase()}/api/projects/${encodeURIComponent(projectId)}/artifacts/${encodeURIComponent(id)}/raw`

function ReceiptPlot({ plot }: { plot: EvidencePlot }) {
  const points = plot.series.flatMap((series) => series.points)
  const minX = Math.min(...points.map((point) => point.x)), maxX = Math.max(...points.map((point) => point.x))
  const minY = Math.min(plot.bars ? 0 : Infinity, ...points.map((point) => point.y))
  const maxY = Math.max(...points.map((point) => point.y))
  const px = (x: number) => 50 + 310 * (x - minX) / (maxX - minX || 1)
  const py = (y: number) => 155 - 115 * (y - minY) / (maxY - minY || 1)
  const palette = ['var(--cad-blue)', 'var(--cad-blue-fg)', 'var(--ctrl-orange)', 'var(--cad-amber)', '#ad7bb7']
  return <figure className="wb-receipt-plot">
    <svg viewBox="0 0 410 205" role="img" aria-label={`${plot.title}: ${plot.y} versus ${plot.x}`}>
      <path d="M50 35 V155 H380" fill="none" stroke="currentColor" />
      {plot.series.map((series, index) => {
        const base = /^Base\b/.test(series.label)
        const color = base ? 'var(--fg-2)' : palette[index % palette.length]
        return <g key={series.label + index} fill={color} stroke={color}>
          {plot.bars
            ? series.points.map((point, i) => <rect key={i} x={px(point.x) - 12} y={py(point.y)} width="24" height={155 - py(point.y)} />)
            : <>
              <polyline points={series.points.map((point) => `${px(point.x)},${py(point.y)}`).join(' ')}
                fill="none" strokeWidth="2" strokeDasharray={base ? '5 4' : undefined} />
              {series.points.map((point, i) => <circle key={i} cx={px(point.x)} cy={py(point.y)} r="3" />)}
            </>}
        </g>
      })}
      <text x="50" y="23" fill="currentColor" fontSize="12">{plot.y}: {minY.toPrecision(3)} … {maxY.toPrecision(3)}</text>
      <text x="50" y="180" fill="currentColor" fontSize="12">{plot.x}: {minX.toPrecision(3)} … {maxX.toPrecision(3)}</text>
    </svg>
    <figcaption>{plot.series.map((series, index) => <span key={series.label + index}>
      <i className={/^Base\b/.test(series.label) ? 'is-base' : ''} />{series.label}
      {plot.bars ? `: ${series.points[0].y.toPrecision(4)} kg` : ''}
    </span>)}</figcaption>
  </figure>
}

/** One evidence surface for native views, all receipt plots and the existing ADB viewer. */
export function EngineeringEvidence({ data, projectId, showViewerButtons = true }: {
  data: Record<string, unknown>
  projectId: string
  showViewerButtons?: boolean
}) {
  const zh = useLocale(state => state.locale) === 'zh'
  const l = (cn: string, en: string) => zh ? cn : en
  const image = record(data.view_image)
  const [selected, setSelected] = useState(typeof image.artifact_ref === 'string' ? 'views' : 'lift')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [imageOpen, setImageOpen] = useState(false)
  const [loaded, setLoaded] = useState<Record<string, Record<string, unknown>>>({})
  const [best, setBest] = useState<AeroBest>()
  const adbs = aeroProducts(data)
  const primary = adbs[0]
  const { casesRef, polarRef } = primary ?? {}
  const receipts = useMemo(() => analysisReceipts(data), [data])
  const pendingKey = useMemo(() => [...new Set(receipts
    .filter(needsEvidenceArtifact)
    .map(evidenceArtifactId)
    .filter((id): id is string => Boolean(id)))].join('|'), [receipts])
  const hydrated = receipts.map((receipt) => {
    const id = evidenceArtifactId(receipt)
    const evidence = id ? loaded[id] : undefined
    return evidence ? hydrateReceipt(receipt, evidence) : receipt
  })
  const plots = engineeringPlots(data, hydrated)
  const tab = selected === 'views' && image.artifact_ref ? 'views'
    : plots.find(item => item.id === selected)?.id ?? (image.artifact_ref ? 'views' : plots[0]?.id)
  const plot = plots.find((item) => item.id === tab)
  const facts = hydrated.flatMap(receipt => {
    const values = analysisFacts(receipt)
    const report = record(receipt.report)
    const failure = record(report.failure).message
    return values.length || typeof failure === 'string' ? [{ receipt, values, failure }] : []
  })
  const setups = hydrated.flatMap(receipt => {
    const native = record(receipt.data)
    const configuration = record(native.configuration)
    if (!Object.keys(configuration).length) return []
    const inputs = record(native.sweepInputs ?? native.sweep_inputs ?? native.effective_setup)
    const overrides = record(configuration.overrides)
    const reference = ['GeomSet', 'ThinGeomSet', 'RefFlag', 'Sref', 'bref', 'cref', 'Xcg', 'Ycg', 'Zcg', 'MachStart', 'BetaStart', 'ReCref']
      .flatMap(key => typeof inputs[key] === 'number' ? [`${key} ${inputs[key]}`] : [])
    return [{ receipt, reference, configuration, overrides }]
  })
  useEffect(() => {
    if (!pendingKey) return
    let cancelled = false
    void Promise.all(pendingKey.split('|').map(async (id) => {
      const response = await fetch(rawUrl(projectId, id), { cache: 'no-store', redirect: 'error' })
      if (!response.ok) throw new Error(`Evidence HTTP ${response.status}`)
      return [id, record(await response.json())] as const
    })).then((entries) => {
      if (!cancelled) setLoaded((current) => ({ ...current, ...Object.fromEntries(entries) }))
    }).catch((caught) => {
      if (!cancelled) setError(caught instanceof Error ? caught.message : String(caught))
    })
    return () => { cancelled = true }
  }, [pendingKey, projectId])
  useEffect(() => {
    if (!casesRef || !polarRef) return
    let cancelled = false
    void loadAeroMetadata(projectId, casesRef, polarRef).then((metadata) => {
      if (!cancelled) setBest(metadata.best)
    }).catch((caught) => {
      if (!cancelled) setError(caught instanceof Error ? caught.message : String(caught))
    })
    return () => { cancelled = true }
  }, [projectId, casesRef, polarRef])
  useEffect(() => {
    if (!imageOpen) return
    const close = (event: KeyboardEvent) => { if (event.key === 'Escape') setImageOpen(false) }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [imageOpen])
  async function view(item: (typeof adbs)[number]) {
    setBusy(true); setError('')
    try {
      const opened = await openAeroProduct(projectId, item)
      if (opened.summary) setBest(opened.summary)
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : String(caught))
    } finally { setBusy(false) }
  }
  if (!image.artifact_ref && !plots.length && !adbs.length && !facts.length && !pendingKey) return null
  const analysisLabels: Record<string, string> = {
    wave_drag: 'WaveDrag', planar_slice: 'PlanarSlice', projection: 'Projection',
    blade_element: l('叶素几何 (BEM)', 'Blade element geometry (BEM)'),
    export_cad: l('CAD 导出', 'CAD exports'), vsp_trim: l('配平检查', 'Trim check'), vsp_study: l('参数研究', 'Parameter study'),
  }
  return <div className="wb-engineering-evidence">
    {(image.artifact_ref || plots.length > 0) && <div className="wb-evidence-tabs">
      <div role="tablist" aria-label="Native engineering evidence">
        {typeof image.artifact_ref === 'string' && <button type="button" role="tab" aria-selected={tab === 'views'}
          onClick={() => setSelected('views')}>{l('工程四视图', 'Engineering views')}</button>}
        {plots.map((item) => <button type="button" role="tab" key={item.id} aria-selected={tab === item.id}
          onClick={() => setSelected(item.id)}>{item.title}</button>)}
      </div>
      <span>{typeof image.artifact_ref === 'string' ? 'PNG' : ''}</span>
    </div>}
    <div className="wb-evidence-stage">
      {tab === 'views' && typeof image.artifact_ref === 'string' && <>
        <button type="button" className="wb-evidence-image" onClick={() => setImageOpen(true)} aria-label={l('放大工程四视图', 'Enlarge engineering views')}>
          <img src={rawUrl(projectId, image.artifact_ref)} alt="Native top, side, front and isometric engineering views" loading="lazy" />
          <span>{l('点击放大四视图', 'Open larger view')}</span>
        </button>
        {imageOpen && createPortal(<div className="wb-evidence-lightbox" role="dialog" aria-modal="true"
          aria-label={l('原生工程四视图', 'Native engineering views')} onClick={() => setImageOpen(false)}>
          <button type="button" aria-label={l('关闭', 'Close')} onClick={() => setImageOpen(false)}><CadIcon name="close" /></button>
          <img src={rawUrl(projectId, image.artifact_ref)} alt="Native top, side, front and isometric engineering views" />
        </div>, document.body)}
      </>}
      {plot && <div role="tabpanel" aria-label={plot.title}><ReceiptPlot plot={plot} /></div>}
      {plot && casesRef && polarRef && best && <div className="wb-polar-best-bar">
        <span>{l('最佳 L/D', 'Best L/D')}: <b>α {best.alpha}°</b> · CL <b>{best.cl?.toFixed(4) ?? '—'}</b>
          {' '}· CDtot <b>{best.cdTotal?.toFixed(4) ?? '—'}</b> · L/D <b>{best.ld?.toFixed(2) ?? '—'}</b></span>
        {primary && <button type="button" className="wb-link" disabled={busy} onClick={() => void view(primary)}>3D Cp</button>}
      </div>}
    </div>
    {facts.map(({ receipt, values, failure }, index) => <div className="wb-analysis-facts" key={evidenceArtifactId(receipt) ?? index}>
      <b>{analysisLabels[String(receipt.analysis)]}</b>
      {typeof failure === 'string' && <p className="wb-note">{l('筛查未通过，已保留样本', 'Screen failed, samples retained')} · {failure}</p>}
      <dl>{values.map(({ label, value }, i) => <div key={`${label}-${i}`}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    </div>)}
    {setups.map(({ receipt, reference, configuration, overrides }, index) => <details className="wb-analysis-facts"
      key={evidenceArtifactId(receipt) ?? index}>
      <summary>{l('原生求解配置', 'Native solver setup')}{typeof receipt.snapshot_label === 'string' && ` · ${receipt.snapshot_label}`}</summary>
      <dl>
        <div><dt>α</dt><dd>{configuration.alpha_source === 'explicit' ? l('显式指定', 'Explicit') : l('沿用模型', 'From model')}</dd></div>
        <div><dt>{l('显式覆写', 'Overrides')}</dt><dd>{Object.entries(overrides).map(([key, value]) => `${key} ${value}`).join(' · ') || l('无', 'None')}</dd></div>
        <div><dt>{l('生效设置', 'Effective settings')}</dt><dd>{reference.join(' · ')}</dd></div>
      </dl>
    </details>)}
    {showViewerButtons && adbs.map((item) => <button type="button" key={item.product.artifact_ref}
      className="wb-link" disabled={busy} onClick={() => void view(item)}>
      3D Cp / {l('尾涡', 'wake')} · {item.product.name}
    </button>)}
    {error && <p role="alert">{error}</p>}
  </div>
}
