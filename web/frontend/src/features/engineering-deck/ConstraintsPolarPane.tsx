/**
 * Constraints & Polar Pane:
 * - Enforces the Honest Baseline rule: NEVER fabricates live aerodynamic numbers after manual edits.
 *   Column header is "基线" (verified frozen baseline snapshot); aero metrics display "—" when unanalyzed
 *   or when the live model has been manually edited without re-solving.
 * - Gate statuses are strictly hash-aligned via evaluateHashAlignedGate.
 */
import { useCandidateView } from '../../agent/candidateView'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { useRelayStore } from '../../domain/relay/relayStore'
import { convertFromSi, displayUnit, useUnitStore } from '../../domain/units/unitSystem'
import { useLocale } from '../../i18n'
import { evaluateHashAlignedGate } from '../../kernel/transport/contractAdapter'
import { useViewer } from '../../viewer/store'

function fmtVal(v: unknown, unit = ''): string {
  if (typeof v !== 'number' || !Number.isFinite(v)) return '—'
  return `${Number(v.toPrecision(4))}${unit ? ` ${unit}` : ''}`
}

function isGeometryQuantity(quantity: string): boolean {
  return /(span|bref|chord|area|sref|length|diameter|aspect|ar|sweep|dihedral|mac)/i.test(quantity)
}

export function ConstraintsPolarPane() {
  const zh = useLocale((s) => s.locale === 'zh')
  const ledger = useLedgerStore((s) => s.ledger)
  const unitSystem = useUnitStore((s) => s.system)
  const candDigest = useCandidateView((s) => s.digest)
  const candOpened = useCandidateView((s) => s.opened)
  const candSnapshot = useCandidateView((s) => s.snapshot)
  const previewDiff = useRelayStore((s) => s.previewDiff)
  const polar = useViewer((s) => s.polar)

  const hasManualDrift = Boolean(
    previewDiff &&
      ((previewDiff.changed_parms?.length ?? 0) > 0 ||
        (previewDiff.added_geoms?.length ?? 0) > 0 ||
        (previewDiff.removed_geoms?.length ?? 0) > 0),
  )

  const activeCandSha = candSnapshot && !candOpened ? candDigest : null
  const gate = evaluateHashAlignedGate(ledger, activeCandSha, zh)
  const specs = Object.values(ledger?.specs ?? {})

  // Build polar points from active VSPAERO .polar OR fallback to ledger verified candidates / buildup
  // Real VSPAERO 3.55 .polar files emit CLtot/CDtot (or CLwtot/CDwtot); legacy/compact tables may use CL/CD.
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

  const ledgerPolarPts = viewerPolarPts.length
    ? viewerPolarPts
    : (ledger?.tradeoff?.verified_candidates ?? [])
        .filter((c) => typeof c.native_cl === 'number' && typeof c.native_cd_total === 'number')
        .map((c, idx) => ({ cl: c.native_cl!, cd: c.native_cd_total!, alpha: idx }))

  const buildupPoint =
    !ledgerPolarPts.length &&
    typeof ledger?.buildup?.lift === 'number' &&
    typeof ledger?.buildup?.drag?.total === 'number'
      ? {
          cl: ledger.buildup.lift,
          cd: ledger.buildup.drag.total,
          ld: ledger.buildup.drag.total > 1e-6 ? ledger.buildup.lift / ledger.buildup.drag.total : null,
          res: ledger.buildup.log10_max_residual ?? null,
        }
      : null

  const polarPts = ledgerPolarPts

  const unconverged =
    candSnapshot?.convergence?.grade === 'unconverged' || candSnapshot?.convergence?.grade === 'invalid'

  return (
    <div className="deck-pane-grid" data-testid="constraints-polar-pane">
      {/* Left: Honest Baseline vs Target Constraints Table */}
      <div className="deck-card">
        <div className="deck-card-head">
          <span>{zh ? '设计约束门禁' : 'Design Specification Gate'}</span>
          <span className="deck-card-sub">
            {gate.alignment === 'pending_verification'
              ? zh
                ? '当前候选快照与账本哈希未对齐 · 门禁待复核'
                : 'Candidate hash mismatch · Pending verification'
              : hasManualDrift
                ? zh
                  ? '模型已手改 · 未重跑气动前气动基线标为 —'
                  : 'Manual edits detected · Aero baseline unverified (—)'
                : ledger?.baseline?.snapshot_sha256
                  ? `sha:${ledger.baseline.snapshot_sha256.slice(0, 8)}`
                  : zh
                    ? '未绑定冻结基线'
                    : 'No frozen baseline'}
          </span>
        </div>

        {specs.length === 0 ? (
          <div className="deck-empty">
            {zh
              ? '暂未设定工程约束指标。可在右侧 AI 协同面板输入设计目标（如“翼展 ≤ 14m，巡航 L/D ≥ 16，静裕度 ≥ 8%”）。'
              : 'No engineering specs defined yet. Describe targets in the AI Copilot to populate the gate.'}
          </div>
        ) : (
          <table className="spec-table">
            <thead>
              <tr>
                <th>{zh ? '指标' : 'Spec'}</th>
                <th>{zh ? '目标范围' : 'Target'}</th>
                <th>{zh ? '基线' : 'Baseline'}</th>
                <th>{zh ? '门禁状态' : 'Gate'}</th>
              </tr>
            </thead>
            <tbody>
              {specs.map((spec) => {
                const ev = ledger?.evidence[spec.id]
                const primaryVal = typeof ev?.value === 'number' ? ev.value : undefined
                // Never fabricate live aerodynamic values when manual edits invalidated the baseline solve
                const aeroDrifted = hasManualDrift && !isGeometryQuantity(spec.quantity)
                const convVal =
                  primaryVal !== undefined ? convertFromSi(primaryVal, spec.unit, unitSystem) : undefined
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
                  <tr key={spec.id}>
                    <td>{spec.name}</td>
                    <td className="num">{targetText}</td>
                    <td className="num">{shownBaseline}</td>
                    <td>
                      <span className={`spec-badge ${badge.cls}`}>{badge.text}</span>
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </div>

      {/* Right: CL-CD Polar SVG */}
      <div className="deck-card">
        <div className="deck-card-head">
          <span>{zh ? '升阻极曲线 (CL – CD)' : 'Drag Polar (CL – CD)'}</span>
          {unconverged && (
            <span className="spec-badge is-fail">{zh ? '求解未收敛' : 'Unconverged'}</span>
          )}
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
            {zh
              ? '运行 VSPAERO 扫攻角或在左侧打开 .adb 气动结果文件后，此处显示实测极曲线。'
              : 'Run a VSPAERO sweep or open an .adb result to display the measured drag polar.'}
          </div>
        )}
      </div>
    </div>
  )
}

function PolarSvg({ points }: { points: Array<{ cl: number; cd: number; alpha: number }> }) {
  const w = 320
  const h = 148
  const pad = { l: 36, r: 12, t: 12, b: 24 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b

  const cds = points.map((p) => p.cd)
  const cls = points.map((p) => p.cl)
  const xMin = Math.min(...cds) * 0.92
  const xMax = Math.max(...cds) * 1.08 + 1e-4
  const yMin = Math.min(...cls) - 0.05
  const yMax = Math.max(...cls) + 0.05

  const sx = (cd: number) => pad.l + ((cd - xMin) / Math.max(1e-6, xMax - xMin)) * pw
  const sy = (cl: number) => pad.t + ph - ((cl - yMin) / Math.max(1e-6, yMax - yMin)) * ph

  const d = points
    .map((p, i) => `${i === 0 ? 'M' : 'L'}${sx(p.cd).toFixed(1)},${sy(p.cl).toFixed(1)}`)
    .join(' ')

  return (
    <svg viewBox={`0 0 ${w} ${h}`} style={{ width: '100%', height: 148 }}>
      <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="var(--border-default)" />
      <line x1={pad.l} y1={pad.t} x2={pad.l} y2={pad.t + ph} stroke="var(--border-default)" />
      <path d={d} fill="none" stroke="var(--accent)" strokeWidth="1.8" />
      {points.map((p, idx) => (
        <circle key={idx} cx={sx(p.cd)} cy={sy(p.cl)} r="2.6" fill="var(--accent)">
          <title>{`α=${p.alpha}° CL=${p.cl.toFixed(3)} CD=${p.cd.toFixed(4)}`}</title>
        </circle>
      ))}
      <text x={pad.l + pw / 2} y={h - 4} fill="var(--text-muted)" fontSize="9.5" textAnchor="middle">
        CDtot
      </text>
      <text x={10} y={pad.t + ph / 2} fill="var(--text-muted)" fontSize="9.5" textAnchor="middle" transform={`rotate(-90 10 ${pad.t + ph / 2})`}>
        CL
      </text>
    </svg>
  )
}
