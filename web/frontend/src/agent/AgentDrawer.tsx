// The Agent drawer: requirements in, a reviewable analysis out, then the workflow.
// It is part of the WebVSP page (bottom of the view area), not a separate app.
import { useEffect, useState } from 'react'
import { useAgent } from './store'
import { agentApi } from './api'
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
  const model = useAgent((s) => s.model)
  const mode = useAgent((s) => s.mode)
  const setMode = useAgent((s) => s.setMode)
  const turn = useAgent((s) => s.turn)
  const script = useAgent((s) => s.script)
  const scriptDraft = useAgent((s) => s.scriptDraft)
  const setScriptDraft = useAgent((s) => s.setScriptDraft)
  const ask = useAgent((s) => s.ask)
  const runScript = useAgent((s) => s.runScript)
  const progress = useAgent((s) => s.progress)
  const memory = useAgent((s) => s.memory)
  const approvePlan = useAgent((s) => s.approvePlan)
  const loadProgress = useAgent((s) => s.loadProgress)
  const loadMemory = useAgent((s) => s.loadMemory)
  const planLedger = useAgent((s) => s.planLedger)
  const loadPlan = useAgent((s) => s.loadPlan)
  const diagnosis = useAgent((s) => s.diagnosis)
  const diagnose = useAgent((s) => s.diagnose)
  const report = useAgent((s) => s.report)
  const generateReport = useAgent((s) => s.generateReport)
  const bundle = useAgent((s) => s.bundle)
  const exportPackage = useAgent((s) => s.exportPackage)
  const [showTrace, setShowTrace] = useState(false)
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
        {model?.configured && <span className="agent-badge" data-testid="agent-model">{model.model}</span>}
        {task && <span className="agent-badge">{task.task_type} · {task.status} · {Math.round(task.progress * 100)}%</span>}
        <span className="agent-spacer" />
        <button className="ghost" onClick={() => void connect()} disabled={busy}>{l('重连', 'Reconnect')}</button>
        <button className="ghost" onClick={toggle} aria-label={l('收起', 'Collapse')}>✕</button>
      </header>

      <div className="agent-modebar" role="tablist" data-testid="agent-modebar">
        {(['ask', 'design', 'script'] as const).map((item) => (
          <button
            key={item}
            type="button"
            role="tab"
            aria-selected={mode === item}
            className={`agent-mode${mode === item ? ' active' : ''}`}
            data-testid={`agent-mode-${item}`}
            onClick={() => setMode(item)}
          >
            {item === 'ask' ? l('问当前模型', 'Ask / Inspect') : item === 'design' ? l('设计', 'Design') : l('脚本', 'Script')}
          </button>
        ))}
        <span className="agent-spacer" />
        <span className="agent-badge">{turn ? `${turn.route.mode} · ${Math.round(turn.route.confidence * 100)}%` : l('等待输入', 'idle')}</span>
      </div>

      <div className="agent-body">
        <div className="agent-column agent-request">
          {mode === 'ask' && (
            <>
              <label className="agent-label" htmlFor="agent-ask">{l('问当前模型', 'Ask the current model')}</label>
              <textarea
                id="agent-ask"
                className="agent-input"
                data-testid="agent-ask"
                value={draft}
                placeholder={l('例如：当前飞机重量是多少？当前模型有哪些几何？', 'e.g. what is the current mass? which geoms are in the model?')}
                onChange={(e) => setDraft(e.target.value)}
              />
              <div className="agent-actions">
                <button className="primary" data-testid="agent-ask-send" disabled={busy || !draft.trim()} onClick={() => void ask(draft)}>
                  {l('提问', 'Ask')}
                </button>
              </div>
            </>
          )}
          {mode === 'script' && (
            <>
              <label className="agent-label" htmlFor="agent-script">{l('Python 脚本（在页面会话执行）', 'Python script (page session)')}</label>
              <textarea
                id="agent-script"
                className="agent-input agent-code"
                data-testid="agent-script"
                value={scriptDraft}
                placeholder={l("例如：print(len(vsp.FindGeoms()))", "e.g. print(len(vsp.FindGeoms()))")}
                onChange={(e) => setScriptDraft(e.target.value)}
              />
              <div className="agent-actions">
                <button className="primary" data-testid="agent-script-run" disabled={busy || !scriptDraft.trim()} onClick={() => void runScript(scriptDraft, false)}>
                  {l('运行', 'Run')}
                </button>
                <button data-testid="agent-script-approve" disabled={busy || !scriptDraft.trim()} onClick={() => void runScript(scriptDraft, true)}>
                  {l('批准写操作并运行', 'Approve writes and run')}
                </button>
              </div>
            </>
          )}
          {mode === 'design' && (
            <>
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
            <button data-testid="agent-plan-generate" disabled={busy || !draft.trim()} onClick={() => void ask(draft)}>{l('生成计划', 'Plan')}</button>
            <button disabled={busy || !project?.requirements} onClick={() => void startDesign()}>{l('开始设计', 'Start design')}</button>
          </div>
          {error && <div className="agent-error" role="alert">{error}</div>}
          {task?.status === 'failed' && (
            <div className="agent-error" role="alert" data-testid="agent-task-error">
              {l('任务失败：', 'Task failed: ')}{String((task.error as { message?: string } | undefined)?.message ?? '')}
            </div>
          )}
          {analysis && (
            <div className="agent-source" data-testid="agent-analysis-source">
              {analysis.source === 'rules+llm' ? l('规则 + 模型语义', 'rules + model semantics') : l('仅规则', 'rules only')}
            </div>
          )}
          {analysis?.ambiguities?.length ? (
            <div className="agent-block" data-testid="agent-ambiguities">
              <h4>{l('需要澄清的表述', 'Ambiguities')}</h4>
              <ul>{analysis.ambiguities.map((item) => <li key={item}>{item}</li>)}</ul>
            </div>
          ) : null}
          {requirements && (
            <dl className="agent-summary" data-testid="agent-requirements">
              <div><dt>MTOW</dt><dd>{fmt(requirements.aircraft.mtow)}</dd></div>
              <div><dt>{l('巡航', 'Cruise')}</dt><dd>{fmt(requirements.mission.cruise_speed)}</dd></div>
              <div><dt>{l('续航', 'Endurance')}</dt><dd>{fmt(requirements.mission.endurance)}</dd></div>
              <div><dt>{l('布局', 'Layout')}</dt><dd>{requirements.aircraft.layout ?? '—'}</dd></div>
              <div><dt>{l('推进', 'Propulsion')}</dt><dd>{requirements.propulsion.type}</dd></div>
            </dl>
          )}
            </>
          )}
        </div>

        <div className="agent-column agent-review">
          {mode === 'ask' && turn?.answer && (
            <div className="agent-block" data-testid="agent-answer">
              <h4>{l('回答', 'Answer')}</h4>
              <p className="agent-answer-text">{turn.answer.answer}</p>
              {turn.answer.warnings?.length ? (
                <ul className="agent-warnings">
                  {turn.answer.warnings.map((warning) => <li key={warning}>{warning}</li>)}
                </ul>
              ) : null}
              <button className="ghost" onClick={() => setShowTrace((value) => !value)}>
                {showTrace ? l('收起轨迹', 'Hide trace') : l(`轨迹 · ${turn.answer.trace.length} 次调用`, `Trace · ${turn.answer.trace.length} calls`)}
              </button>
              {showTrace && (
                <ul className="agent-trace" data-testid="agent-trace">
                  {turn.answer.trace.map((step, index) => (
                    <li key={`${step.tool}-${index}`}>
                      <code>{step.tool}</code>
                      {step.api_calls.length ? <span> · {step.api_calls.join(' → ')}</span> : null}
                      {step.error ? <span className="agent-error"> · {step.error}</span> : null}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
          {mode === 'ask' && turn && !turn.answer && (
            <div className="agent-block" data-testid="agent-route">
              <h4>{l('路由', 'Route')}</h4>
              <p>{turn.route.mode} · {turn.route.reason}</p>
              {turn.plan && <p>{turn.plan.steps.join(' → ')}</p>}
              {turn.script && <p>{turn.script.hint}</p>}
            </div>
          )}
          {mode === 'script' && script && (
            <div className="agent-block" data-testid="agent-script-result">
              <h4>{l('脚本结果', 'Script result')} · {script.effects.kind}</h4>
              <p>{script.effects.reason}</p>
              {script.result && (
                <pre className="agent-code-out">{script.result.ok
                  ? `${script.result.stdout || ''}${script.result.value !== null ? `
=> ${JSON.stringify(script.result.value)}` : ''}`
                  : script.result.error}</pre>
              )}
            </div>
          )}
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
          {mode === 'design' && (
            <div className="agent-block" data-testid="agent-plan">
              <h4>{l('设计计划', 'Design plan')}</h4>
              {turn?.plan ? (
                <>
                  <ol className="agent-plan-list" data-testid="agent-plan-steps">
                    {(planLedger?.tasks ?? turn.plan.steps.map((step, index) => ({
                      id: `step-${index}`, name: step, status: 'pending', depends_on: [], note: '',
                    }))).map((task) => (
                      <li key={task.id} className={`plan-${task.status}`}>
                        <span className="plan-dot" aria-hidden="true" />
                        {task.name}
                        {task.status !== 'pending' ? <em> · {task.status}</em> : null}
                      </li>
                    ))}
                  </ol>
                  <div className="agent-actions">
                    <button className="primary" data-testid="agent-plan-approve" disabled={busy} onClick={() => void approvePlan()}>
                      {l('批准计划并开始', 'Approve and start')}
                    </button>
                    <button className="ghost" onClick={() => { void loadPlan(); void loadProgress() }}>{l('刷新进度', 'Refresh')}</button>
                  </div>
                </>
              ) : (
                <p className="inspector-empty">{l('先在左侧输入设计目标并提问，Agent 会给出计划。', 'Describe a design goal first.')}</p>
              )}
            </div>
          )}
          {progress && (
            <div className="agent-block" data-testid="agent-progress">
              <h4>{l('进度', 'Progress')}</h4>
              {progress.facts.length > 0 && <p>{l('事实：', 'Facts: ')}{progress.facts.join('；')}</p>}
              <ul className="agent-trace">
                {progress.verified.map((item) => (
                  <li key={item.name}><code>{item.name}</code> · {item.status} · {item.detail}</li>
                ))}
              </ul>
              {progress.risks.length > 0 && (
                <ul className="agent-warnings">{progress.risks.map((risk) => <li key={risk}>{risk}</li>)}</ul>
              )}
              <p className="inspector-note">{l('下一步：', 'Next: ')}{progress.next_steps.join(' → ')}</p>
            </div>
          )}
          <div className="agent-actions">
            <button className="ghost" data-testid="agent-diagnose" onClick={() => void diagnose()}>{l('诊断约束', 'Diagnose')}</button>
            <button className="ghost" data-testid="agent-report" onClick={() => void generateReport()}>{l('生成报告', 'Report')}</button>
            <button className="ghost" data-testid="agent-package" onClick={() => void exportPackage()}>{l('导出设计包', 'Package')}</button>
            <button className="ghost" data-testid="agent-memory" onClick={() => void loadMemory()}>{l('项目记忆', 'Memory')}</button>
          </div>
          {report && (
            <div className="agent-block" data-testid="agent-report-result">
              <h4>{l('设计报告', 'Report')} <span className="agent-source">{report.summary_source}</span></h4>
              <p>{report.summary}</p>
              <div className="agent-actions">
                <a className="agent-link" href={agentApi.artifactUrl(report.artifact_id)} target="_blank" rel="noreferrer">
                  {l('打开报告（HTML）', 'Open report (HTML)')}
                </a>
                {report.pdf_artifact_id && (
                  <a className="agent-link" href={agentApi.artifactUrl(report.pdf_artifact_id)} target="_blank" rel="noreferrer">
                    {l('PDF', 'PDF')}
                  </a>
                )}
              </div>
            </div>
          )}
          {bundle && (
            <div className="agent-block" data-testid="agent-package-result">
              <h4>{l('设计包', 'Design package')}</h4>
              <p>{bundle.files} {l('个文件', 'files')} · {Math.round(bundle.size_bytes / 1024)} KB</p>
              <a className="agent-link" href={agentApi.artifactUrl(bundle.artifact_id)} target="_blank" rel="noreferrer">
                {l('下载 ZIP', 'Download ZIP')}
              </a>
            </div>
          )}
          {diagnosis && (
            <div className="agent-block" data-testid="agent-diagnosis">
              <h4>{l('约束诊断', 'Diagnosis')} <span className="agent-source">{diagnosis.source}</span></h4>
              <p>{diagnosis.summary}</p>
              {diagnosis.causes.length > 0 && (
                <ul>{diagnosis.causes.map((cause) => <li key={cause.text}>{cause.text}</li>)}</ul>
              )}
              {diagnosis.repairs.map((repair) => (
                <div key={repair.id} className="agent-concept">
                  <div className="agent-concept-name">{repair.label}</div>
                  <div className="agent-concept-meta">
                    {repair.parameter ?? ''} {repair.change ?? ''} · {repair.expected_effect}
                  </div>
                  {repair.side_effects.length > 0 && (
                    <div className="agent-concept-risk">{repair.side_effects.join('；')}</div>
                  )}
                </div>
              ))}
            </div>
          )}
          {memory && (
            <div className="agent-block" data-testid="agent-memory-panel">
              <h4>{l('项目记忆', 'Project memory')}</h4>
              <ul className="agent-trace">
                {[...memory.facts, ...memory.decisions, ...memory.rejected, ...memory.assumptions].map((item, index) => (
                  <li key={`${item.kind}-${index}`}><code>{item.kind}</code> · {item.text}</li>
                ))}
              </ul>
              {memory.risks.length > 0 && <ul className="agent-warnings">{memory.risks.map((risk) => <li key={risk.text}>{risk.text}</li>)}</ul>}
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
