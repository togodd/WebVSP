/**
 * Constraints & Polar Pane (C1–C3):
 * - Enforces the Honest Baseline rule: NEVER fabricates live aerodynamic numbers after manual edits.
 * - Composes `ConstraintsDrawers` (Spec/Mission/CSV) + `PolarCharts` (CL-CD Polar & Convergence History).
 */
import { useEffect, useRef, useState } from 'react'
import { useCandidateView } from '../../agent/candidateView'
import { useAgent } from '../../agent/store'
import type { LedgerSpec } from '../../agent/transport/ledgerClient'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { useRelayStore } from '../../domain/relay/relayStore'
import { convertFromSi, displayUnit, useUnitStore } from '../../domain/units/unitSystem'
import { useLocale } from '../../i18n'
import { artifactRawUrl } from '../../kernel/transport/candidateArtifacts'
import { evaluateHashAlignedGate } from '../../kernel/transport/contractAdapter'
import { parseHistory, parsePolar, type HistoryCase, type Polar } from '../../viewer/adb'
import { useViewer } from '../../viewer/store'
import { ClosureChecklistBar } from './ClosureChecklistBar'
import { ConstraintsDrawers, type ConstraintsDrawerKind } from './ConstraintsDrawers'
import { downloadChartContainerSvg, downloadCsv } from './deckExport'
import { FidelityDisclosure } from './FidelityDisclosure'
import { ConvergenceHistorySvg, PolarSvg } from './PolarCharts'
import { ProvenanceBadge } from './ProvenanceBadge'

function fmtVal(v: unknown, unit = ''): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return `${Number(v.toPrecision(4))}${unit ? ` ${unit}` : ''}`
}

function isGeometryQuantity(quantity: string): boolean {
  return /(span|bref|chord|area|sref|length|diameter|aspect|ar|sweep|dihedral|mac)/i.test(quantity)
}

export function ConstraintsPolarPane() {
  const zh = useLocale((s) => s.locale === 'zh')
  const projectId = useAgent((s) => s.projectId)
  const ledger = useLedgerStore((s) => s.ledger)
  const error = useLedgerStore((s) => s.error)
  const updateLedger = useLedgerStore((s) => s.updateLedger)
  const unitSystem = useUnitStore((s) => s.system)
  const candDigest = useCandidateView((s) => s.digest)
  const candOpened = useCandidateView((s) => s.opened)
  const candSnapshot = useCandidateView((s) => s.snapshot)
  const previewDiff = useRelayStore((s) => s.previewDiff)
  const viewerPolar = useViewer((s) => s.polar)

  const polarCardRef = useRef<HTMLDivElement>(null)
  const historyCardRef = useRef<HTMLDivElement>(null)

  const [drawer, setDrawer] = useState<ConstraintsDrawerKind>('none')
  const [editingSpec, setEditingSpec] = useState<LedgerSpec | null>(null)
  const [sidecarPolar, setSidecarPolar] = useState<Polar | null>(null)
  const [historyCases, setHistoryCases] = useState<HistoryCase[]>([])

  const polarRef = ledger?.buildup?.polar_artifact_ref ?? null
  const historyRef = ledger?.buildup?.history_artifact_ref ?? null
  useEffect(() => {
    let cancelled = false
    if (!projectId || !polarRef) {
      setSidecarPolar(null)
    } else {
      fetch(artifactRawUrl(projectId, polarRef), { cache: 'no-store' })
        .then((r) => (r.ok ? r.text() : ''))
        .then((txt) => {
          if (!cancelled) setSidecarPolar(txt ? parsePolar(txt) : null)
        })
        .catch(() => {
          if (!cancelled) setSidecarPolar(null)
        })
    }
    if (!projectId || !historyRef) {
      setHistoryCases([])
    } else {
      fetch(artifactRawUrl(projectId, historyRef), { cache: 'no-store' })
        .then((r) => (r.ok ? r.text() : ''))
        .then((txt) => {
          if (!cancelled) setHistoryCases(txt ? parseHistory(txt) : [])
        })
        .catch(() => {
          if (!cancelled) setHistoryCases([])
        })
    }
    return () => {
      cancelled = true
    }
  }, [projectId, polarRef, historyRef])

  const polar = viewerPolar ?? sidecarPolar
  const hasManualDrift = Boolean(
    previewDiff &&
      ((previewDiff.changed_parms?.length ?? 0) > 0 ||
        (previewDiff.added_geoms?.length ?? 0) > 0 ||
        (previewDiff.removed_geoms?.length ?? 0) > 0),
  )

  const activeCandSha = candSnapshot && !candOpened ? candDigest : null
  const gate = evaluateHashAlignedGate(ledger, activeCandSha, zh)
  const specs = Object.values(ledger?.specs ?? {})

  const handleDeleteSpec = async (removeId: string) => {
    if (!projectId) return
    await updateLedger(projectId, { specs: specs.filter((s) => s.id !== removeId) })
  }

  const findCol = (names: string[]) =>
    names.map((n) => polar?.columns.indexOf(n) ?? -1).find((i) => i >= 0) ?? -1
  const iCl = findCol(['CL', 'CLtot', 'CLwtot'])
  const iCd = findCol(['CDtot', 'CD', 'CDwtot'])
  const iAoa = findCol(['AoA', 'Alpha'])
  const viewerPolarPts =
    polar && iCl >= 0 && iCd >= 0
      ? polar.rows
          .map((r) => ({ cl: r[iCl], cd: r[iCd], alpha: iAoa >= 0 ? r[iAoa] : 0 }))
          .filter((p) => Number.isFinite(p.cl) && Number.isFinite(p.cd))
      : []

  const polarPts = viewerPolarPts.length
    ? viewerPolarPts
    : (ledger?.tradeoff?.verified_candidates ?? [])
        .filter((c) => typeof c.native_cl === 'number' && typeof c.native_cd_total === 'number')
        .map((c, idx) => ({ cl: c.native_cl!, cd: c.native_cd_total!, alpha: idx }))

  const buildupPoint =
    !polarPts.length &&
    typeof ledger?.buildup?.lift === 'number' &&
    typeof ledger?.buildup?.drag?.total === 'number'
      ? {
          cl: ledger.buildup.lift,
          cd: ledger.buildup.drag.total,
          ld: ledger.buildup.drag.total > 1e-6 ? ledger.buildup.lift / ledger.buildup.drag.total : null,
          res: ledger.buildup.log10_max_residual ?? null,
        }
      : null

  const unconverged =
    candSnapshot?.convergence?.grade === 'unconverged' || candSnapshot?.convergence?.grade === 'invalid'

  return (
    <div className="deck-pane-stack" data-testid="constraints-polar-pane">
      <ClosureChecklistBar />

      {projectId && (
        <div className="deck-action-bar">
          <Button
            size="xs"
            variant={drawer === 'spec' ? 'primary' : 'ghost'}
            data-testid="deck-open-add-spec"
            onClick={() => {
              if (drawer === 'spec' && !editingSpec) {
                setDrawer('none')
              } else {
                setEditingSpec(null)
                setDrawer('spec')
              }
            }}
          >
            {zh ? '+ 添加约束指标' : '+ Add Spec'}
          </Button>
          <Button size="xs" variant={drawer === 'mission' ? 'primary' : 'ghost'} data-testid="deck-open-mission-editor" onClick={() => setDrawer(drawer === 'mission' ? 'none' : 'mission')}>
            {zh ? '编辑任务剖面' : 'Mission Profile'}
          </Button>
          <Button size="xs" variant={drawer === 'load_cases' ? 'primary' : 'ghost'} data-testid="deck-open-load-cases" onClick={() => setDrawer(drawer === 'load_cases' ? 'none' : 'load_cases')}>
            {zh ? '装载工况' : 'Load Cases'}
          </Button>
          <Button size="xs" variant={drawer === 'csv' ? 'primary' : 'ghost'} data-testid="deck-open-csv-import" onClick={() => setDrawer(drawer === 'csv' ? 'none' : 'csv')}>
            {zh ? '导入外部 CSV 曲线' : 'Import External CSV'}
          </Button>
          {specs.length > 0 && (
            <Button
              size="xs"
              variant="ghost"
              data-testid="export-specs-csv"
              onClick={() =>
                downloadCsv(
                  ['ID', 'Name', 'Quantity', 'Unit', 'Lower', 'Upper', 'Hard', 'SourceTag', 'Status', 'Value'],
                  specs.map((s) => {
                    const ev = ledger?.evidence[s.id]
                    const aeroDrifted = hasManualDrift && !isGeometryQuantity(s.quantity)
                    const masked = gate.alignment === 'pending_verification' || aeroDrifted
                    return [
                      s.id,
                      s.name,
                      s.quantity,
                      s.unit,
                      s.lower ?? '',
                      s.upper ?? '',
                      s.hard,
                      s.source_tag ?? 'user_input',
                      masked ? 'pending' : (ev?.status ?? 'unverified'),
                      masked ? '' : (ev?.value ?? ''),
                    ]
                  }),
                  'engineering-specs.csv',
                )
              }
            >
              {zh ? '导出指标 CSV' : 'Export Specs CSV'}
            </Button>
          )}
          {ledger?.mission_closure && (
            <span className="deck-card-sub" style={{ marginLeft: 'auto' }} data-testid="mission-closure-pill">
              {zh ? '任务闭合' : 'Mission'}: <strong>{ledger.mission_closure.status}</strong>
              {typeof ledger.mission_closure.range_km === 'number'
                ? (() => {
                    const r = convertFromSi(ledger.mission_closure.range_km, 'km', unitSystem)
                    return ` · ${r.value.toFixed(1)} ${r.unit}`
                  })()
                : ''}
            </span>
          )}
        </div>
      )}

      {error && <div className="deck-error" style={{ margin: '0 12px' }}>{error}</div>}

      <ConstraintsDrawers
        drawer={drawer}
        projectId={projectId}
        specs={specs}
        editingSpec={editingSpec}
        zh={zh}
        onClose={() => {
          setEditingSpec(null)
          setDrawer('none')
        }}
      />

      <div className="deck-pane-grid">
        <div className="deck-card">
          <div className="deck-card-head">
            <span>{zh ? '设计约束门禁' : 'Design Specification Gate'}</span>
            <span className="deck-card-sub">
              {gate.alignment === 'pending_verification'
                ? zh ? '当前候选快照与账本哈希未对齐 · 门禁待复核' : 'Candidate hash mismatch · Pending verification'
                : hasManualDrift
                  ? zh ? '模型已手改 · 未重跑气动前气动基线标为 —' : 'Manual edits detected · Aero baseline unverified (—)'
                  : ledger?.baseline?.snapshot_sha256
                    ? `sha:${ledger.baseline.snapshot_sha256.slice(0, 8)}`
                    : zh ? '未绑定冻结基线' : 'No frozen baseline'}
            </span>
          </div>

          {specs.length === 0 ? (
            <div className="deck-empty">
              {zh
                ? '暂未设定工程约束指标。点击上方“+ 添加约束指标”直接录入，或在右侧 AI 协同面板输入设计目标。'
                : 'No engineering specs defined yet. Click "+ Add Spec" above or describe targets in the AI Copilot.'}
            </div>
          ) : (
            <table className="spec-table">
              <thead>
                <tr>
                  <th>{zh ? '指标' : 'Spec'}</th>
                  <th>{zh ? '目标范围' : 'Target'}</th>
                  <th>{zh ? '基线' : 'Baseline'}</th>
                  <th>{zh ? '来源' : 'Source'}</th>
                  <th>{zh ? '门禁状态' : 'Gate'}</th>
                  {projectId && <th />}
                </tr>
              </thead>
              <tbody>
                {specs.map((spec: LedgerSpec) => {
                  const ev = ledger?.evidence[spec.id]
                  const primaryVal = typeof ev?.value === 'number' ? ev.value : undefined
                  const aeroDrifted = hasManualDrift && !isGeometryQuantity(spec.quantity)
                  const convVal = primaryVal !== undefined ? convertFromSi(primaryVal, spec.unit, unitSystem) : undefined
                  const shownBaseline =
                    gate.alignment === 'pending_verification' || aeroDrifted
                      ? '—'
                      : fmtVal(convVal?.value, convVal?.unit ?? displayUnit(spec.unit, unitSystem))

                  const convLo = spec.lower != null ? convertFromSi(spec.lower, spec.unit, unitSystem) : null
                  const convHi = spec.upper != null ? convertFromSi(spec.upper, spec.unit, unitSystem) : null
                  const dispUnit = displayUnit(spec.unit, unitSystem)
                  const fBound = (v: number) => Number(v.toPrecision(4)).toString()
                  const targetText =
                    convLo && convHi
                      ? `${fBound(convLo.value)} ~ ${fBound(convHi.value)} ${dispUnit}`
                      : convLo
                        ? `≥ ${fBound(convLo.value)} ${dispUnit}`
                        : convHi
                          ? `≤ ${fBound(convHi.value)} ${dispUnit}`
                          : '—'

                  const badge =
                    gate.alignment === 'pending_verification' || aeroDrifted
                      ? { cls: 'is-pending', text: zh ? '待复核' : 'Pending' }
                      : ev?.status === 'pass'
                        ? { cls: 'is-pass', text: zh ? '通过' : 'Pass' }
                        : ev?.status === 'fail'
                          ? { cls: 'is-fail', text: zh ? '超限' : 'Fail' }
                          : { cls: 'is-neutral', text: zh ? '未测' : 'Unverified' }

                  return (
                    <tr key={spec.id} data-testid={`spec-row-${spec.id}`}>
                      <td>{spec.name}</td>
                      <td className="num">{targetText}</td>
                      <td className="num">{shownBaseline}</td>
                      <td><ProvenanceBadge tag={spec.source_tag ?? 'user_input'} zh={zh} /></td>
                      <td><span className={`spec-badge ${badge.cls}`}>{badge.text}</span></td>
                      {projectId && (
                        <td style={{ whiteSpace: 'nowrap' }}>
                          <button
                            type="button"
                            className="deck-icon-del"
                            data-testid={`spec-edit-btn-${spec.id}`}
                            title={zh ? '编辑指标' : 'Edit spec'}
                            aria-label={`Edit ${spec.name}`}
                            onClick={() => {
                              setEditingSpec(spec)
                              setDrawer('spec')
                            }}
                          >
                            ✎
                          </button>
                          <button type="button" className="deck-icon-del" title={zh ? '删除指标' : 'Remove spec'} aria-label={`Remove ${spec.name}`} onClick={() => void handleDeleteSpec(spec.id)}>
                            ×
                          </button>
                        </td>
                      )}
                    </tr>
                  )
                })}
              </tbody>
            </table>
          )}
        </div>

        <div className="deck-right-col">
          <div className="deck-card" ref={polarCardRef}>
            <div className="deck-card-head">
              <span>{zh ? '升阻极曲线 (CL – CD)' : 'Drag Polar (CL – CD)'}</span>
              <div className="deck-export-btns">
                {(polarPts.length >= 2 || buildupPoint) && <ProvenanceBadge tag="native_evidence" zh={zh} />}
                {unconverged && <span className="spec-badge is-fail">{zh ? '求解未收敛' : 'Unconverged'}</span>}
                {polarPts.length >= 2 && (
                  <>
                    <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(polarCardRef.current, 'drag-polar.svg')}>SVG</Button>
                    <Button size="xs" variant="ghost" onClick={() => downloadCsv(['Alpha_deg', 'CL', 'CD', 'L_D'], polarPts.map((p) => [p.alpha, p.cl, p.cd, p.cd > 1e-6 ? p.cl / p.cd : '']), 'drag-polar.csv')}>CSV</Button>
                  </>
                )}
              </div>
            </div>

            {polarPts.length >= 2 ? (
              <PolarSvg points={polarPts} />
            ) : buildupPoint ? (
              <div className="deck-empty" style={{ textAlign: 'left', fontFamily: 'var(--font-mono)' }}>
                <div>{zh ? '账本已验证气动单点基线：' : 'Verified ledger aero baseline:'}</div>
                <div style={{ marginTop: 6, color: 'var(--text-primary)' }}>
                  CL = {buildupPoint.cl.toFixed(3)} · CD = {buildupPoint.cd.toFixed(4)}
                  {buildupPoint.ld != null ? ` · L/D = ${buildupPoint.ld.toFixed(2)}` : ''}
                  {buildupPoint.res != null ? ` · log10(res) = ${buildupPoint.res.toFixed(2)}` : ''}
                </div>
              </div>
            ) : (
              <div className="deck-empty">
                {zh ? '运行 VSPAERO 扫攻角或在左侧打开 .adb 气动结果文件后，此处显示实测极曲线。' : 'Run a VSPAERO sweep or open an .adb result to display the measured drag polar.'}
              </div>
            )}
            <FidelityDisclosure fidelity={ledger?.buildup?.fidelity} zh={zh} compact />
          </div>

          {historyCases.length > 0 && (
            <div className="deck-card" ref={historyCardRef} data-testid="vspaero-convergence-card">
              <div className="deck-card-head">
                <span>{zh ? 'VSPAERO 收敛残差历史 (.history)' : 'VSPAERO Convergence History (.history)'}</span>
                <div className="deck-export-btns">
                  <Button size="xs" variant="ghost" onClick={() => downloadChartContainerSvg(historyCardRef.current, 'vspaero-convergence.svg')}>SVG</Button>
                  <Button
                    size="xs"
                    variant="ghost"
                    onClick={() =>
                      downloadCsv(
                        ['Case', 'Alpha_deg', 'Iter', 'CL', 'CD', 'Log10_L2_Res', 'Log10_Max_Res'],
                        historyCases.flatMap((c) => c.points.map((p) => [c.caseNumber, c.alpha, p.iter, p.cl, p.cd, p.l2Residual ?? '', p.maxResidual ?? ''])),
                        'vspaero-convergence.csv',
                      )
                    }
                  >
                    CSV
                  </Button>
                </div>
              </div>
              <ConvergenceHistorySvg cases={historyCases} />
            </div>
          )}

          {(ledger?.external_curves?.length ?? 0) > 0 && (
            <div className="deck-card" data-testid="external-curves-card">
              <div className="deck-card-head">
                <span>{zh ? '已导入外部曲线' : 'Imported External Curves'}</span>
              </div>
              <table className="spec-table">
                <thead>
                  <tr>
                    <th>{zh ? '名称' : 'Name'}</th>
                    <th>X / Y</th>
                    <th>{zh ? '点数' : 'Rows'}</th>
                    <th>{zh ? '来源' : 'Source'}</th>
                  </tr>
                </thead>
                <tbody>
                  {ledger!.external_curves.map((c) => (
                    <tr key={c.name}>
                      <td>{c.name}</td>
                      <td className="num">{c.x_column} / {c.y_column}</td>
                      <td className="num">{c.row_count}</td>
                      <td>{c.source}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
