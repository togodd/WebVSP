/** High-density Project Engineering Ledger view (5 coupled conceptual design objects + decision SVGs). */
import type { LedgerStatus, LedgerVerifiedCandidate, ProjectLedger } from '../transport/ledgerClient'
import {
  CgPotatoSvg,
  ConstraintEnvelopeSvg,
  DesignTreeView,
  DynamicsModesView,
  SpanwiseLoadSvg,
  TradeoffComparisonView,
  VnEnvelopeSvg,
} from './LedgerCharts'
import './ledger.css'

const STATUS_LABELS: Record<LedgerStatus, [string, string]> = {
  pass: ['通过', 'Pass'],
  fail: ['超限', 'Fail'],
  stale: ['过期', 'Stale'],
  unverified: ['未验', 'Unverified'],
}

function Pill({ status, l }: { status?: string; l: (cn: string, en: string) => string }) {
  const key = (status === 'pass' || status === 'fail' || status === 'stale' ? status : 'unverified') as LedgerStatus
  return <span className={`wb-led-pill is-${key}`} data-status={key}>{l(...STATUS_LABELS[key])}</span>
}

function fmt(value: number | null | undefined, digits = 4): string {
  return typeof value === 'number' && Number.isFinite(value) ? Number(value.toPrecision(digits)).toString() : '—'
}

export function LedgerPanel({
  ledger,
  loading,
  onRefresh,
  onPreviewCandidate,
  onFocusGeom,
  onOpenAdb,
  onRollback,
  onExportReviewPackage,
  l,
}: {
  ledger: ProjectLedger | null
  loading: boolean
  onRefresh: () => void
  onPreviewCandidate?: (candidateRef: string) => Promise<void>
  onFocusGeom?: (geomId: string) => Promise<void>
  onOpenAdb?: (cand: LedgerVerifiedCandidate) => Promise<void>
  onRollback?: (candidateRef: string) => Promise<void>
  onExportReviewPackage?: () => void
  l: (cn: string, en: string) => string
}) {
  const specs = Object.values(ledger?.specs ?? {})
  const evidence = ledger?.evidence ?? {}
  const baseline = ledger?.baseline ?? null
  const buildup = ledger?.buildup ?? null
  const wb = ledger?.weight_balance ?? null
  const env = ledger?.constraint_envelope ?? null
  const mc = ledger?.mission_closure ?? null
  const curves = ledger?.external_curves ?? []
  const tradeoff = ledger?.tradeoff ?? null
  const airfoils = ledger?.airfoil_studies ?? []
  const loadsWeight = ledger?.loads_weight ?? null
  const dynamics = ledger?.dynamics ?? null
  const designTree = ledger?.design_tree ?? []

  return (
    <div className="wb-ledger" data-testid="wb-ledger-panel">
      <header className="wb-led-head">
        <div>
          <b>{l('项目工程账本', 'Project Engineering Ledger')}</b>
          <span className="wb-led-ver" data-testid="wb-ledger-version">v{ledger?.version ?? 0}</span>
        </div>
        <div className="wb-led-actions">
          {onExportReviewPackage && (
            <button
              type="button"
              className="wb-ghost"
              disabled={!baseline}
              onClick={onExportReviewPackage}
              data-testid="wb-export-review-package"
              title={l('零重算导出含 .vsp3/.py/CAD/SVG 报告与 SHA-256 清单的设计评审包', 'Export review package (.zip) with .vsp3, script, CAD, SVG report & SHA-256 manifest')}
            >
              {l('导出评审包 (.zip)', 'Export Review (.zip)')}
            </button>
          )}
          <button type="button" className="wb-ghost" disabled={loading} onClick={onRefresh} data-testid="wb-ledger-refresh">
            {loading ? l('同步中…', 'Syncing…') : l('刷新', 'Refresh')}
          </button>
        </div>
      </header>

      {ledger && (
        <div
          className={`wb-led-gate ${ledger.recommendation_blocked ? 'is-blocked' : specs.length ? 'is-ready' : ''}`}
          data-testid="wb-ledger-gate"
          data-blocked={ledger.recommendation_blocked ? 'true' : 'false'}
        >
          <b>
            {ledger.recommendation_blocked
              ? l(`推荐已阻断（${ledger.blocking.length} 项硬约束未闭环）`, `Recommendation blocked (${ledger.blocking.length} hard constraints open)`)
              : specs.length > 0
                ? l('所有硬约束已验证通过', 'All hard constraints verified')
                : l('尚未锁定项目工程约束', 'No project constraints locked yet')}
          </b>
          {ledger.blocking.length > 0 && (
            <ul className="wb-led-blockers">
              {ledger.blocking.map((b) => (
                <li key={b.spec_id}>
                  <code>{b.spec_id}</code> · <Pill status={b.status} l={l} /> <span>{b.reason}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <section className="wb-led-card" data-testid="wb-ledger-baseline">
        <div className="wb-led-card-head">
          <span>1. {l('冻结基线 ModelBaseline', 'Frozen ModelBaseline')}</span>
          {baseline && <code>#{baseline.snapshot_sha256.slice(0, 8)} · {baseline.length_unit}</code>}
        </div>
        {baseline ? (
          <dl className="wb-led-kv">
            <div><dt>{l('快照', 'Snapshot')}</dt><dd><code>{baseline.snapshot_ref}</code></dd></div>
            <div><dt>{l('工作区', 'Workspace')}</dt><dd><code>{baseline.workspace_path ?? '—'}</code></dd></div>
            {baseline.des_path && <div><dt>.des</dt><dd><code>{baseline.des_path}</code></dd></div>}
          </dl>
        ) : <p className="wb-note">{l('未绑定冻结 .vsp3 基线。', 'No frozen .vsp3 baseline bound.')}</p>}
      </section>

      <section className="wb-led-card" data-testid="wb-ledger-specs">
        <div className="wb-led-card-head">
          <span>2. {l('任务与硬/软约束 MissionSpec', 'Constraints & MissionSpec')}</span>
          <span>{specs.length} {l('项', 'specs')}</span>
        </div>
        {specs.length > 0 ? (
          <table className="wb-led-table">
            <thead>
              <tr>
                <th>{l('约束', 'Spec')}</th>
                <th>{l('限值', 'Bounds')}</th>
                <th>{l('实测 / 余量', 'Value / Margin')}</th>
                <th>{l('状态', 'Status')}</th>
              </tr>
            </thead>
            <tbody>
              {specs.map((spec) => {
                const ev = evidence[spec.id]
                const margins = ev?.margins ? Object.values(ev.margins) : []
                const margin = margins.length ? Math.min(...margins) : undefined
                const boundText = [
                  spec.lower != null ? `≥${spec.lower}` : '',
                  spec.upper != null ? `≤${spec.upper}` : '',
                ].filter(Boolean).join(' ')
                return (
                  <tr key={spec.id} data-testid={`wb-spec-${spec.id}`} data-status={ev?.status ?? 'unverified'}>
                    <td>
                      <b>{spec.name}</b>
                      <small className="wb-led-sub">
                        {spec.id} · {spec.hard ? l('硬', 'Hard') : l('软', 'Soft')} · {spec.quantity}
                      </small>
                      {(ev?.reason || ev?.stale_reason) && (
                        <small className="wb-led-reason">{ev.reason || ev.stale_reason}</small>
                      )}
                    </td>
                    <td><code>{boundText} {spec.unit}</code></td>
                    <td>
                      <code>{fmt(ev?.value)} {ev?.unit ?? spec.unit}</code>
                      {margin !== undefined && <small className="wb-led-sub">Δ {margin >= 0 ? '+' : ''}{fmt(margin, 3)}</small>}
                    </td>
                    <td><Pill status={ev?.status} l={l} /></td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        ) : <p className="wb-note">{l('暂无工程约束。', 'No constraints defined.')}</p>}
      </section>

      <section className="wb-led-card" data-testid="wb-ledger-buildup">
        <div className="wb-led-card-head">
          <span>3. {l('多分析阻力与性能合成 MultiAnalysisBuildup', 'Multi-Analysis Buildup')}</span>
          <Pill status={buildup?.status} l={l} />
        </div>
        {buildup ? (
          <>
            <dl className="wb-led-kv">
              <div><dt>CD0 ({l('寄生', 'Parasite')})</dt><dd><code>{fmt(buildup.drag?.parasite)}</code></dd></div>
              <div><dt>CDi ({l('诱导', 'Induced')})</dt><dd><code>{fmt(buildup.drag?.induced)}</code></dd></div>
              {buildup.drag?.wave !== undefined && <div><dt>CDw ({l('波阻', 'Wave')})</dt><dd><code>{fmt(buildup.drag?.wave)}</code></dd></div>}
              <div><dt>CD ({l('合成总阻', 'Total')})</dt><dd><code>{fmt(buildup.drag?.total)}</code></dd></div>
              <div><dt>CL / Cm</dt><dd><code>{fmt(buildup.lift)} / {fmt(buildup.pitching_moment)}</code></dd></div>
              <div><dt>log10(Res)</dt><dd><code>{fmt(buildup.log10_max_residual, 3)}</code></dd></div>
              <div><dt>{l('空机质量', 'Empty Mass')}</dt><dd><code>{fmt(buildup.mass?.mass_kg)} kg</code></dd></div>
              {buildup.reference?.sref && <div><dt>Sref</dt><dd><code>{fmt(buildup.reference.sref)} {buildup.length_unit}²</code></dd></div>}
            </dl>
            <SpanwiseLoadSvg buildup={buildup} l={l} />
            {buildup.gaps && Object.keys(buildup.gaps).length > 0 && (
              <ul className="wb-led-gaps">
                {Object.entries(buildup.gaps).map(([k, msg]) => <li key={k}><code>{k}</code>: {msg}</li>)}
              </ul>
            )}
            {curves.length > 0 && (
              <p className="wb-led-sub">{l('外部参考曲线', 'External CSV curves')}: {curves.map(c => `${c.name} (${c.row_count})`).join(', ')}</p>
            )}
          </>
        ) : <p className="wb-note">{l('尚未合成同快照多分析证据。', 'No multi-analysis buildup yet.')}</p>}
      </section>

      <section className="wb-led-card" data-testid="wb-ledger-wb">
        <div className="wb-led-card-head">
          <span>4. {l('载重重心与静裕度 WeightBalanceEnvelope', 'Weight & Balance Envelope')}</span>
          <Pill status={wb?.status} l={l} />
        </div>
        {wb && wb.cases.length > 0 ? (
          <>
            <dl className="wb-led-kv">
              <div><dt>{l('前重心', 'Fwd CG')}</dt><dd><code>{fmt(wb.forward_cg_m)} m</code></dd></div>
              <div><dt>{l('后重心', 'Aft CG')}</dt><dd><code>{fmt(wb.aft_cg_m)} m</code></dd></div>
              <div><dt>{l('中性点 Xnp', 'Xnp')}</dt><dd><code>{fmt(wb.neutral_point_m)} m</code></dd></div>
              <div><dt>{l('最小静裕度', 'Min SM')}</dt><dd><code>{wb.min_static_margin != null ? `${(wb.min_static_margin * 100).toFixed(2)}%` : '—'}</code></dd></div>
            </dl>
            <CgPotatoSvg wb={wb} potato={loadsWeight?.cg_potato} l={l} />
            {wb.reason && <p className="wb-led-reason">{wb.reason}</p>}
          </>
        ) : loadsWeight?.cg_potato?.points?.length ? (
          <CgPotatoSvg potato={loadsWeight.cg_potato} l={l} />
        ) : <p className="wb-note">{l('需要 MassProp 基准与装载工况。', 'Requires MassProp baseline and load cases.')}</p>}
      </section>

      <section className="wb-led-card" data-testid="wb-ledger-envelope">
        <div className="wb-led-card-head">
          <span>5. {l('约束包线、多推进任务闭合与 IPOPT 权衡', 'Constraints, Mission Closure & IPOPT Tradeoff')}</span>
          <Pill status={mc?.status ?? env?.status ?? tradeoff?.status} l={l} />
        </div>
        <dl className="wb-led-kv">
          <div><dt>{l('Raymer T/W-W/S', 'Raymer T/W-W/S')}</dt><dd>{env ? <Pill status={env.status} l={l} /> : '—'}</dd></div>
          {mc?.propulsion_type === 'fuel' ? (
            <>
              <div><dt>{l('燃油消耗 (Breguet)', 'Fuel Burn (Breguet)')}</dt><dd><code>{fmt(mc.fuel_required_kg)} / {fmt(mc.fuel_available_after_reserve_kg)} kg</code></dd></div>
              {mc.range_km != null && <div><dt>{l('任务航程', 'Mission Range')}</dt><dd><code>{fmt(mc.range_km)} km</code></dd></div>}
            </>
          ) : (
            <>
              <div><dt>{l('任务能量闭合', 'Mission Energy')}</dt><dd>{mc ? <code>{fmt(mc.energy_wh)} / {fmt(mc.available_after_reserve_wh)} Wh</code> : '—'}</dd></div>
              {mc?.margin_wh != null && <div><dt>{l('能量余量', 'Energy Margin')}</dt><dd><code>{mc.margin_wh >= 0 ? '+' : ''}{fmt(mc.margin_wh)} Wh</code></dd></div>}
            </>
          )}
          {(env?.aerosandbox_version || tradeoff?.aerosandbox_version) && (
            <div><dt>AeroSandbox</dt><dd><code>v{env?.aerosandbox_version ?? tradeoff?.aerosandbox_version}</code></dd></div>
          )}
        </dl>
        {env && <ConstraintEnvelopeSvg envelope={env} buildup={buildup} l={l} />}
        {tradeoff && (
          <TradeoffComparisonView
            tradeoff={tradeoff}
            onPreviewCandidate={onPreviewCandidate}
            onFocusGeom={onFocusGeom}
            onOpenAdb={onOpenAdb}
            l={l}
          />
        )}
        {(mc?.reason || env?.reason) && <p className="wb-led-reason">{mc?.reason || env?.reason}</p>}
      </section>

      {(airfoils.length > 0 || loadsWeight) && (
        <section className="wb-led-card" data-testid="wb-ledger-loads">
          <div className="wb-led-card-head">
            <span>6. {l('2D 翼型 (NeuralFoil) · Class II 重量与 V-n 包线', '2D Airfoil · Class II Weight & V-n Loads')}</span>
            <Pill status={loadsWeight?.status ?? airfoils.at(-1)?.status} l={l} />
          </div>
          {airfoils.length > 0 && (
            <dl className="wb-led-kv" data-testid="wb-airfoil-summary">
              {airfoils.slice(-1).map(af => (
                <div key={af.airfoil} style={{ gridColumn: '1 / -1' }}>
                  <dt>NeuralFoil · {af.airfoil} (Re={fmt(af.condition.reynolds, 2)}, M={fmt(af.condition.mach, 3)})</dt>
                  <dd><code>Clmax={fmt(af.summary.cl_max)} · Cdmin={fmt(af.summary.cd_min, 4)} · Mdd={fmt(af.summary.mach_dd)} · CLmax3D≈{fmt(af.summary.cl_max_3d_est)}</code></dd>
                </div>
              ))}
            </dl>
          )}
          {loadsWeight?.class2_weights && (
            <dl className="wb-led-kv" data-testid="wb-class2-weights">
              <div><dt>{l('Class II 空重', 'Class II Empty')}</dt><dd><code>{fmt(loadsWeight.class2_weights.breakdown_kg.empty_total)} kg ({(loadsWeight.class2_weights.empty_weight_fraction * 100).toFixed(1)}%)</code></dd></div>
              <div><dt>{l('机翼 / 机身', 'Wing / Fuse')}</dt><dd><code>{fmt(loadsWeight.class2_weights.breakdown_kg.wing)} / {fmt(loadsWeight.class2_weights.breakdown_kg.fuselage)} kg</code></dd></div>
            </dl>
          )}
          {loadsWeight?.vn_envelope && <VnEnvelopeSvg vn={loadsWeight.vn_envelope} l={l} />}
          {loadsWeight?.reason && <p className="wb-led-reason">{loadsWeight.reason}</p>}
        </section>
      )}

      {dynamics && (
        <section className="wb-led-card" data-testid="wb-ledger-dynamics">
          <div className="wb-led-card-head">
            <span>7. {l('4-DOF 动态模态与舵面配平 (MIL-F-8785C)', '4-DOF Dynamic Modes & Trim (MIL-F-8785C)')}</span>
            <Pill status={dynamics.status} l={l} />
          </div>
          <DynamicsModesView dynamics={dynamics} l={l} />
        </section>
      )}

      {designTree.length > 0 && (
        <section className="wb-led-card" data-testid="wb-ledger-tree">
          <div className="wb-led-card-head">
            <span>8. {l('设计树血缘与分支回滚 DesignTree', 'Design Tree Lineage & Rollback')}</span>
            <span>{designTree.length} {l('节点', 'nodes')}</span>
          </div>
          <DesignTreeView
            nodes={designTree}
            activeRef={baseline?.snapshot_ref}
            onRollback={onRollback}
            onPreviewCandidate={onPreviewCandidate}
            l={l}
          />
        </section>
      )}
    </div>
  )
}
