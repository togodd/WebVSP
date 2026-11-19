// The Agent drawer: requirements in, a reviewable analysis out, then the workflow.
// It is part of the WebVSP page (bottom of the view area), not a separate app.
import { useEffect } from 'react'
import { useAgent } from './store'
import type { Concept, Quantity } from './api'
import { useLocale } from '../i18n'
import './agent.css'

const fmt = (q: Quantity | null | undefined, digits = 1) => {
  if (!q) return '—'
  // Seconds are the workflow's unit; hours are what a designer reads.
  if (q.normalized_unit === 's' && q.normalized_value >= 3600) {
    return `${Number((q.normalized_value / 3600).toFixed(2))} h`
  }
  return `${Number(q.normalized_value.toFixed(digits))} ${q.normalized_unit}`
}

export function AgentDrawer() {
  const open = useAgent((s) => s.open)
  const busy = useAgent((s) => s.busy)
  const error = useAgent((s) => s.error)
  const connected = useAgent((s) => s.connected)
  const draft = useAgent((s) => s.draft)
  const analysis = useAgent((s) => s.analysis)
  const project = useAgent((s) => s.project)
  const task = useAgent((s) => s.task)
  const toggle = useAgent((s) => s.toggle)
  const setDraft = useAgent((s) => s.setDraft)
  const connect = useAgent((s) => s.connect)
  const analyze = useAgent((s) => s.analyze)
  const startDesign = useAgent((s) => s.startDesign)
  const decide = useAgent((s) => s.decide)
  const refresh = useAgent((s) => s.refresh)
  const zh = useLocale((s) => s.locale) === 'zh'
  const l = (cn: string, en: string) => (zh ? cn : en)

  useEffect(() => { if (open && !connected) void connect() }, [open, connected, connect])
  useEffect(() => {
    if (!open || !project?.pending_approval) return
    const timer = setInterval(() => void refresh(), 1500)
    return () => clearInterval(timer)
  }, [open, project?.pending_approval, refresh])

  if (!open) return null

  const approval = project?.pending_approval ?? null
  const concepts: Concept[] = approval?.payload.concepts ?? project?.concepts ?? []
  const requirements = analysis?.requirements ?? project?.requirements ?? null

  return (
    <section className="agent-drawer" data-testid="agent-drawer" aria-label={l('飞机设计 Agent', 'Aircraft design agent')}>
      <header className="agent-head">
        <span className="agent-title">{l('设计 Agent', 'Design agent')}</span>
        <span className={`agent-badge ${connected ? 'ok' : 'off'}`}>
          {connected ? l('已连接后端', 'backend connected') : l('未连接后端', 'backend offline')}
        </span>
        {task && <span className="agent-badge">{task.task_type} · {task.status} · {Math.round(task.progress * 100)}%</span>}
        <span className="agent-spacer" />
        <button className="ghost" onClick={() => void connect()} disabled={busy}>{l('重连', 'Reconnect')}</button>
        <button className="ghost" onClick={toggle} aria-label={l('收起', 'Collapse')}>✕</button>
      </header>

      <div className="agent-body">
        <div className="agent-column agent-request">
          <label className="agent-label" htmlFor="agent-request">{l('需求描述', 'Requirement')}</label>
          <textarea
            id="agent-request"
            className="agent-input"
            data-testid="agent-request"
            value={draft}
            placeholder={l('例如：10 kg、巡航 50 km/h、续航 2 小时、常规布局、电动固定翼无人机', 'e.g. 10 kg, 50 km/h cruise, 2 h endurance, conventional electric UAV')}
            onChange={(e) => setDraft(e.target.value)}
          />
          <div className="agent-actions">
            <button data-testid="agent-analyze" disabled={busy || !draft.trim()} onClick={() => void analyze(false)}>{l('分析需求', 'Analyze')}</button>
            <button className="primary" data-testid="agent-apply" disabled={busy || !analysis?.ready} onClick={() => void analyze(true)}>{l('确认需求', 'Confirm requirements')}</button>
            <button disabled={busy || !project?.requirements} onClick={() => void startDesign()}>{l('开始设计', 'Start design')}</button>
          </div>
          {error && <div className="agent-error" role="alert">{error}</div>}
          {task?.status === 'failed' && (
            <div className="agent-error" role="alert" data-testid="agent-task-error">
              {l('任务失败：', 'Task failed: ')}{String((task.error as { message?: string } | undefined)?.message ?? '')}
            </div>
          )}
          {requirements && (
            <dl className="agent-summary" data-testid="agent-requirements">
              <div><dt>MTOW</dt><dd>{fmt(requirements.aircraft.mtow)}</dd></div>
              <div><dt>{l('巡航', 'Cruise')}</dt><dd>{fmt(requirements.mission.cruise_speed)}</dd></div>
              <div><dt>{l('续航', 'Endurance')}</dt><dd>{fmt(requirements.mission.endurance)}</dd></div>
              <div><dt>{l('布局', 'Layout')}</dt><dd>{requirements.aircraft.layout ?? '—'}</dd></div>
              <div><dt>{l('推进', 'Propulsion')}</dt><dd>{requirements.propulsion.type}</dd></div>
            </dl>
          )}
        </div>

        <div className="agent-column agent-review">
          {analysis?.questions?.length ? (
            <div className="agent-block" data-testid="agent-questions">
              <h4>{l('需要确认', 'Needs answers')}</h4>
              <ul>
                {analysis.questions.filter((q) => q.priority !== 'P2').map((q) => (
                  <li key={q.id}><span className={`prio ${q.priority}`}>{q.priority}</span>{q.text}</li>
                ))}
              </ul>
            </div>
          ) : null}
          {analysis?.concerns?.length ? (
            <div className="agent-block" data-testid="agent-concerns">
              <h4>{l('工程风险', 'Engineering concerns')}</h4>
              <ul>
                {analysis.concerns.map((c, i) => (
                  <li key={i}><span className={`sev ${c.severity}`}>{c.severity}</span>{c.reason}</li>
                ))}
              </ul>
            </div>
          ) : null}
          {analysis?.notes?.length ? (
            <div className="agent-block agent-notes">
              <h4>{l('推断说明', 'Inferences')}</h4>
              <ul>{analysis.notes.map((note, i) => <li key={i}>{note}</li>)}</ul>
            </div>
          ) : null}
        </div>

        <div className="agent-column agent-decide">
          {approval ? (
            <div className="agent-block agent-approval" data-testid="agent-approval">
              <h4>{approval.summary}</h4>
              {concepts.map((concept) => (
                <div key={concept.id} className="agent-concept">
                  <div className="agent-concept-name">{concept.name}</div>
                  <div className="agent-concept-meta">
                    {concept.screening.estimated_mass_kg ? `${concept.screening.estimated_mass_kg} kg` : '—'}
                    {' · '}
                    {concept.screening.endurance_h ? `${concept.screening.endurance_h} h` : '—'}
                  </div>
                  {concept.risks.length ? <div className="agent-concept-risk">{concept.risks.join('；')}</div> : null}
                  <button className="primary" disabled={busy} onClick={() => void decide(concept)}>
                    {l('批准', 'Approve')}
                  </button>
                </div>
              ))}
            </div>
          ) : (
            <div className="agent-block">
              <h4>{l('设计阶段', 'Stage')}</h4>
              <div className="agent-stage">{project?.project.stage ?? l('尚未开始', 'not started')}</div>
              {project?.revisions?.length ? (
                <div className="agent-revisions">
                  {project.revisions.map((revision) => (
                    <div key={revision.id}>{revision.id} · {revision.status}</div>
                  ))}
                </div>
              ) : null}
            </div>
          )}
          {project?.events?.length ? (
            <div className="agent-block agent-events">
              <h4>{l('最近事件', 'Recent events')}</h4>
              <ul>{project.events.slice(0, 5).map((event) => <li key={`${event.at}-${event.message}`}>{event.message}</li>)}</ul>
            </div>
          ) : null}
        </div>
      </div>
    </section>
  )
}
