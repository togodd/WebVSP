/**
 * The engineering inspector: what the agent knows about the design right now.
 *
 * It reads the project state the backend already exposes — requirements, sizing,
 * the concept comparison and tool evidence — so the numbers on screen are the
 * numbers the workflow used, not a copy.
 */
import { useEffect } from 'react'
import { useAgent } from './store'
import type { SizingResult } from './projectTypes'
import { useLocale } from '../i18n'
import './agent.css'

const num = (value: number | null | undefined, digits = 2) =>
  value === null || value === undefined ? '—' : Number(value.toFixed(digits))

export function EngineeringInspector() {
  const project = useAgent((s) => s.project)
  const connected = useAgent((s) => s.connected)
  const refresh = useAgent((s) => s.refresh)
  const connect = useAgent((s) => s.connect)
  const zh = useLocale((s) => s.locale) === 'zh'
  const l = (cn: string, en: string) => (zh ? cn : en)

  useEffect(() => {
    if (!connected) {
      void connect()
      return
    }
    const refreshVisible = () => {
      if (document.visibilityState !== 'hidden') void refresh()
    }
    refreshVisible()
    const timer = setInterval(refreshVisible, 10000)
    document.addEventListener('visibilitychange', refreshVisible)
    return () => {
      clearInterval(timer)
      document.removeEventListener('visibilitychange', refreshVisible)
    }
  }, [connected, connect, refresh])

  if (!project) {
    return (
      <div className="inspector" data-testid="engineering-inspector">
        <p className="inspector-empty">{l('尚未连接 Agent 后端。', 'The agent backend is not connected.')}</p>
      </div>
    )
  }

  const requirements = project.requirements
  const comparison = project.comparison
  const sizing = project.sizing
  const approved = sizing?.concept_id

  return (
    <div className="inspector" data-testid="engineering-inspector">
      <div className="inspector-head">
        <span>{l('项目阶段', 'Project stage')}</span>
        <span className="inspector-stage">{project.project.stage}</span>
      </div>

      <section className="inspector-section">
        <h3>{l('需求', 'Requirements')}</h3>
        {requirements ? (
          <dl className="inspector-grid">
            <div><dt>MTOW</dt><dd>{requirements.aircraft.mtow ? `${num(requirements.aircraft.mtow.normalized_value, 1)} kg` : '—'}</dd></div>
            <div><dt>{l('巡航', 'Cruise')}</dt><dd>{requirements.mission.cruise_speed ? `${num(requirements.mission.cruise_speed.normalized_value, 1)} m/s` : '—'}</dd></div>
            <div><dt>{l('续航', 'Endurance')}</dt><dd>{requirements.mission.endurance ? `${num(requirements.mission.endurance.normalized_value / 3600, 2)} h` : '—'}</dd></div>
            <div><dt>{l('布局', 'Layout')}</dt><dd>{requirements.aircraft.layout ?? '—'}</dd></div>
            <div><dt>{l('推进', 'Propulsion')}</dt><dd>{requirements.propulsion.type}</dd></div>
            <div><dt>{l('翼展限制', 'Span limit')}</dt><dd>{requirements.aircraft.wingspan_limit ? `${num(requirements.aircraft.wingspan_limit.normalized_value, 1)} m` : '—'}</dd></div>
          </dl>
        ) : (
          <p className="inspector-empty">{l('还没有确认需求。', 'No confirmed requirements yet.')}</p>
        )}
      </section>

      {comparison && (
        <section className="inspector-section" data-testid="inspector-comparison">
          <h3>
            {l('概念比较', 'Concept comparison')}
            {comparison.recommended_id && (
              <span className="inspector-hint">
                {l('推荐：', 'recommended: ')}{comparison.recommended_id.replace('concept-', '')}
              </span>
            )}
          </h3>
          <div className="inspector-table-scroll">
            <table className="inspector-table">
              <thead>
                <tr>
                  <th>{l('方案', 'Concept')}</th>
                  <th className="metric">{l('面积', 'Area')}</th>
                  <th className="metric">{l('失速', 'Stall')}</th>
                  <th className="metric">{l('功率', 'Power')}</th>
                  <th className="metric">L/D</th>
                  <th>{l('状态', 'Status')}</th>
                </tr>
              </thead>
              <tbody>
                {comparison.results.map((result) => {
                  const candidate = comparison.candidates.find((item) => item.id === result.concept_id)
                  const hard = result.constraints.filter((item) => item.severity !== 'soft')
                  const violated = hard.filter((item) => item.status === 'violated').length
                  const incomplete = !hard.length || hard.some((item) => item.status === 'inconclusive')
                  return (
                    <tr
                      key={result.concept_id}
                      className={`${result.concept_id === comparison.recommended_id ? 'recommended' : ''}${result.concept_id === approved ? ' approved' : ''}`}
                    >
                      <td title={candidate?.name}>{result.concept_id.replace('concept-', '')}</td>
                      <td className="metric">{num(result.wing_area_m2)} m²</td>
                      <td className="metric">{num(result.stall_speed_mps, 1)} m/s</td>
                      <td className="metric">{num(result.cruise_power_w, 0)} W</td>
                      <td className="metric">{num(result.lift_to_drag, 1)}</td>
                      <td className={violated ? 'bad' : incomplete ? undefined : 'good'}>{violated ? l(`${violated} 项越界`, `${violated} violated`)
                        : incomplete ? l('证据不足', 'Incomplete evidence') : l('通过初筛', 'Screened')}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          {comparison.warnings.length > 0 && (
            <ul className="inspector-warnings">
              {comparison.warnings.map((warning) => <li key={warning}>{warning}</li>)}
            </ul>
          )}
        </section>
      )}

      {sizing && <SizingDetails sizing={sizing} zh={zh} />}

      {project.performance && (
        <section className="inspector-section" data-testid="inspector-performance">
          <h3>
            {l('巡航性能', 'Cruise performance')}
            {project.performance.matched_alpha_deg !== null && (
              <span className="inspector-hint">
                {l('匹配攻角 ', 'at alpha ')}{num(project.performance.matched_alpha_deg, 1)}°
              </span>
            )}
          </h3>
          <dl className="inspector-grid">
            <div><dt>{l('所需 CL', 'CL needed')}</dt><dd>{num(project.performance.required_cl, 3)}</dd></div>
            <div><dt>L/D</dt><dd>{num(project.performance.lift_to_drag, 1)}</dd></div>
            <div><dt>{l('巡航功率', 'Power')}</dt><dd>{num(project.performance.cruise_power_w, 0)} W</dd></div>
            <div><dt>{l('续航', 'Endurance')}</dt><dd>{num(project.performance.endurance_h, 2)} h</dd></div>
            <div><dt>{l('航程', 'Range')}</dt><dd>{num(project.performance.range_km, 0)} km</dd></div>
            <div><dt>{l('失速速度', 'Stall')}</dt><dd>{num(project.performance.stall_speed_mps, 1)} m/s</dd></div>
          </dl>
          {project.performance.warnings.length > 0 && (
            <ul className="inspector-warnings">
              {project.performance.warnings.map((warning) => <li key={warning}>{warning}</li>)}
            </ul>
          )}
        </section>
      )}

      {project.constraints_summary && project.constraints_summary.items.length > 0 && (
        <section className="inspector-section" data-testid="inspector-constraints">
          <h3>
            {l('约束汇总', 'Constraints')}
            <span className={`inspector-gate ${project.constraints_summary.ready_to_freeze ? 'ok' : 'blocked'}`}>
              {project.constraints_summary.ready_to_freeze
                ? l('可冻结', 'ready to freeze')
                : project.constraints_summary.blocking.length
                  ? l(`${project.constraints_summary.blocking.length} 项阻塞`, `${project.constraints_summary.blocking.length} blocking`)
                  : l('待验证', 'Unverified')}
            </span>
          </h3>
          <div className="inspector-table-scroll">
            <table className="inspector-table">
              <thead>
                <tr>
                  <th>{l('来源', 'Source')}</th>
                  <th>{l('约束', 'Constraint')}</th>
                  <th>{l('实测', 'Measured')}</th>
                  <th>{l('状态', 'Status')}</th>
                </tr>
              </thead>
              <tbody>
                {project.constraints_summary.items.map((item) => (
                  <tr key={`${item.source}-${item.name}`} className={item.status === 'satisfied' ? '' : 'blocked-row'}>
                    <td>{item.source}</td>
                    <td title={item.expression}>{item.name}</td>
                    <td>{item.measured ?? '—'}{item.unit ? ` ${item.unit}` : ''}</td>
                    <td className={item.status === 'satisfied' ? 'good' : item.status === 'violated' ? 'bad' : 'warn'}>
                      {item.status}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      <section className="inspector-section">
        <h3>{l('证据', 'Evidence')}</h3>
        <p className="inspector-note">
          {l('工具调用 ', 'Tool calls ')}{project.tool_executions?.length ?? 0}
          {l(' 次；revision ', '; revisions ')}{project.revisions.length}
        </p>
        {project.events.length > 0 && (
          <ul className="inspector-events">
            {project.events.slice(0, 4).map((event) => <li key={`${event.at}-${event.message}`}>{event.message}</li>)}
          </ul>
        )}
      </section>
    </div>
  )
}

function SizingDetails({ sizing, zh }: { sizing: SizingResult; zh: boolean }) {
  const l = (cn: string, en: string) => (zh ? cn : en)
  return (
    <section className="inspector-section" data-testid="inspector-sizing">
      <h3>{l('已批准方案尺寸', 'Approved sizing')} <span className="inspector-hint">{sizing.concept_id.replace('concept-', '')}</span></h3>
      <dl className="inspector-grid">
        <div><dt>{l('翼面积', 'Wing area')}</dt><dd>{num(sizing.wing_area_m2)} m²</dd></div>
        <div><dt>{l('翼展', 'Span')}</dt><dd>{num(sizing.span_m)} m</dd></div>
        <div><dt>{l('展弦比', 'AR')}</dt><dd>{num(sizing.aspect_ratio, 1)}</dd></div>
        <div><dt>{l('失速速度', 'Stall')}</dt><dd>{num(sizing.stall_speed_mps, 1)} m/s</dd></div>
        <div><dt>{l('巡航功率', 'Cruise power')}</dt><dd>{num(sizing.cruise_power_w, 0)} W</dd></div>
        <div><dt>{l('电池/燃油', 'Energy mass')}</dt><dd>{num(sizing.mass.energy_storage_kg)} kg</dd></div>
        <div><dt>{l('结构', 'Structure')}</dt><dd>{num(sizing.mass.structure_kg)} kg</dd></div>
        <div><dt>{l('质量预算余量', 'Mass spare')}</dt><dd>{num(sizing.mass.spare_kg ?? sizing.constraints.find((item) => item.name === 'mass_budget')?.measured)} kg</dd></div>
      </dl>
      <ul className="inspector-constraints">
        {sizing.constraints.map((item) => (
          <li key={item.name} className={item.status}>
            <span className={`dot ${item.status}`} aria-hidden="true" />
            {item.expression}
          </li>
        ))}
      </ul>
    </section>
  )
}
