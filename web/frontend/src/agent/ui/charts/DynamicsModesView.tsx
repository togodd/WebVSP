/** MIL-F-8785C 4-DOF Dynamic Modes Level Badges, Modal Table, and Elevator Trim Summary. */
import type { LedgerDynamicMode, LedgerDynamics } from '../../transport/ledgerClient'

function fmt(value: number | null | undefined, digits = 3): string {
  return typeof value === 'number' && Number.isFinite(value) ? Number(value.toPrecision(digits)).toString() : '—'
}

function LevelBadge({ level }: { level?: number }) {
  if (level == null) return <span className="wb-led-pill is-unverified">—</span>
  const cls = level === 1 ? 'is-pass' : level === 2 ? 'is-stale' : 'is-fail'
  return <span className={`wb-led-pill ${cls}`} data-mil-level={level}>L{level}</span>
}

export function DynamicsModesView({
  dynamics,
  l,
}: {
  dynamics: LedgerDynamics
  l: (cn: string, en: string) => string
}) {
  if (dynamics.status === 'unverified' || !dynamics.longitudinal || !dynamics.lateral_directional) {
    return (
      <div className="wb-led-dyn" data-testid="wb-dynamics-view" data-status="unverified">
        <p className="wb-led-reason">{dynamics.reason ?? l('缺少原生惯量或动导数，动态模态未验证。', 'Missing native inertia or damping derivatives.')}</p>
        {dynamics.missing_fields && dynamics.missing_fields.length > 0 && (
          <ul className="wb-led-gaps">
            {dynamics.missing_fields.map(f => <li key={f}><code>{f}</code></li>)}
          </ul>
        )}
      </div>
    )
  }

  const rows: Array<{ key: string; label: string; mode: LedgerDynamicMode; metric: string }> = [
    {
      key: 'sp', label: l('短周期 Short Period', 'Short Period'),
      mode: dynamics.longitudinal.short_period,
      metric: `ωn=${fmt(dynamics.longitudinal.short_period.omega_n_rad_s)} rad/s · ζ=${fmt(dynamics.longitudinal.short_period.zeta)}`,
    },
    {
      key: 'ph', label: l('长周期 Phugoid', 'Phugoid'),
      mode: dynamics.longitudinal.phugoid,
      metric: `ωn=${fmt(dynamics.longitudinal.phugoid.omega_n_rad_s)} rad/s · ζ=${fmt(dynamics.longitudinal.phugoid.zeta)}`,
    },
    {
      key: 'dr', label: l('荷兰滚 Dutch Roll', 'Dutch Roll'),
      mode: dynamics.lateral_directional.dutch_roll,
      metric: `ωn=${fmt(dynamics.lateral_directional.dutch_roll.omega_n_rad_s)} rad/s · ζ=${fmt(dynamics.lateral_directional.dutch_roll.zeta)}`,
    },
    {
      key: 'roll', label: l('滚转收敛 Roll', 'Roll Mode'),
      mode: dynamics.lateral_directional.roll,
      metric: `τr=${fmt(dynamics.lateral_directional.roll.tau_r_s)} s`,
    },
    {
      key: 'spiral', label: l('螺旋模态 Spiral', 'Spiral Mode'),
      mode: dynamics.lateral_directional.spiral,
      metric: dynamics.lateral_directional.spiral.stable
        ? `T1/2=${fmt(dynamics.lateral_directional.spiral.t_half_s)} s`
        : `T2=${fmt(dynamics.lateral_directional.spiral.t_double_s)} s`,
    },
  ]

  // Compact pole-zero s-plane scatter SVG for the 5 modes
  const w = 320
  const h = 88
  const pad = { l: 34, r: 14, t: 10, b: 18 }
  const pw = w - pad.l - pad.r
  const ph = h - pad.t - pad.b
  const poles = rows.map(r => ({ key: r.key, re: r.mode.eigenvalue[0], im: r.mode.eigenvalue[1], lvl: r.mode.mil_level }))
  const reMin = Math.min(-2, ...poles.map(p => p.re)) * 1.15
  const reMax = Math.max(0.5, ...poles.map(p => p.re)) * 1.15
  const imMax = Math.max(1, ...poles.map(p => Math.abs(p.im))) * 1.2
  const sx = (re: number) => pad.l + ((re - reMin) / Math.max(reMax - reMin, 1e-6)) * pw
  const sy = (im: number) => pad.t + ph - ((im - 0) / Math.max(imMax, 1e-6)) * ph

  return (
    <div className="wb-led-dyn" data-testid="wb-dynamics-view" data-status={dynamics.status}>
      <div className="wb-led-chart" data-testid="wb-svg-dynamics">
        <div className="wb-led-chart-title">
          <span>{l('4-DOF 模态极点分布 (MIL-F-8785C)', '4-DOF Modal s-Plane (MIL-F-8785C)')}</span>
          <LevelBadge level={dynamics.overall_mil_level} />
        </div>
        <svg viewBox={`0 0 ${w} ${h}`} className="wb-led-svg" role="img" aria-label="Dynamic modes s-plane">
          <line x1={sx(0)} y1={pad.t} x2={sx(0)} y2={pad.t + ph} stroke="#ef4444" strokeOpacity="0.55" strokeDasharray="3 2" />
          <line x1={pad.l} y1={pad.t + ph} x2={pad.l + pw} y2={pad.t + ph} stroke="currentColor" strokeOpacity="0.35" />
          {poles.map(p => {
            const fill = p.lvl === 1 ? '#22c55e' : p.lvl === 2 ? '#f59e0b' : '#ef4444'
            return (
              <g key={p.key}>
                <circle cx={sx(p.re)} cy={sy(Math.abs(p.im))} r="3.4" fill={fill} />
                <text x={sx(p.re) + 4} y={Math.max(pad.t + 8, sy(Math.abs(p.im)) - 2)} fontSize="7.5" fill={fill}>{p.key}</text>
              </g>
            )
          })}
          <text x={pad.l + pw / 2} y={h - 4} textAnchor="middle" fontSize="8" fill="currentColor" fillOpacity="0.75">Re(λ) [1/s]</text>
          <text x={4} y={pad.t + 9} fontSize="8" fill="currentColor" fillOpacity="0.7">|Im| {fmt(imMax, 2)}</text>
        </svg>
      </div>
      <table className="wb-led-table">
        <thead>
          <tr>
            <th>{l('模态', 'Mode')}</th>
            <th>{l('频率 / 阻尼 / 时间常数', 'Metrics')}</th>
            <th>MIL</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(r => (
            <tr key={r.key} data-testid={`wb-mode-${r.key}`}>
              <td><b>{r.label}</b></td>
              <td><code>{r.metric}</code></td>
              <td><LevelBadge level={r.mode.mil_level} /></td>
            </tr>
          ))}
        </tbody>
      </table>
      {dynamics.trim && (
        <div className="wb-led-trim" data-testid="wb-dynamics-trim">
          <small className="wb-led-sub">
            <b>{l('舵面配平', 'Control Trim')}</b> ({dynamics.trim.control_surface ?? '—'}):{' '}
            {dynamics.trim.status === 'unverified'
              ? dynamics.trim.reason
              : `${l('峰值偏角', 'Peak |δ|')}=${fmt(dynamics.trim.peak_abs_deflection_deg, 3)}° / ±${fmt(dynamics.trim.max_deflection_deg, 2)}°`}
          </small>
        </div>
      )}
    </div>
  )
}
