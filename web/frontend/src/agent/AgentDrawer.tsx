// The agent panel: one conversation, a living design document, and a plan that moves.
// There are no modes: a sentence, a knob or a what-if all act on the same design.
import { useEffect, useState } from 'react'
import { useAgent } from './store'
import { agentApi } from './api'
import type { Concept, DesignParam } from './api'
import { useLocale } from '../i18n'
import './agent.css'

const fmtNumber = (value: number | null | undefined, digits = 2) =>
  value === null || value === undefined ? '—' : Number(value.toFixed(digits))

function Knob({ param }: { param: DesignParam }) {
  const patchParam = useAgent((s) => s.patchParam)
  const busy = useAgent((s) => s.busy)
  const [value, setValue] = useState(param.value ?? 0)
  const [text, setText] = useState(param.value !== null && param.value !== undefined ? String(param.value) : '')
  useEffect(() => {
    setValue(param.value ?? 0)
    setText(param.value !== null && param.value !== undefined ? String(param.value) : '')
  }, [param.value])
  if (param.kind === 'enum') {
    return (
      <div className="agent-knob" data-testid={`agent-knob-${param.name}`}>
        <span className="agent-knob-head"><span>{param.label}</span><b>{param.labels[param.value_text ?? ''] ?? param.value_text ?? '—'}</b></span>
        <div className="agent-segments">
          {param.options.map((option) => (
            <button
              key={option}
              type="button"
              disabled={busy}
              className={param.value_text === option ? 'active' : ''}
              onClick={() => void patchParam(param.name, option)}
            >
              {param.labels[option] ?? option}
            </button>
          ))}
        </div>
      </div>
    )
  }
  if (param.value === null || param.value === undefined) return null
  const min = param.min ?? 0
  const max = param.max ?? Math.max(value * 2, 1)
  const step = param.step ?? 0.1
  const commit = () => {
    const parsed = Number(text)
    if (Number.isFinite(parsed) && parsed !== value) {
      setValue(parsed)
      void patchParam(param.name, parsed)
    }
  }
  return (
    <label className="agent-knob" data-testid={`agent-knob-${param.name}`}>
      <span className="agent-knob-head">
        <span>{param.label}{param.locked ? ' · 锁定' : ''}</span>
        <span className="agent-knob-value">
          <input
            className="agent-knob-number"
            type="number"
            min={min}
            max={max}
            step={step}
            value={text}
            disabled={busy}
            aria-label={`${param.label} (${param.unit})`}
            onChange={(event) => setText(event.target.value)}
            onBlur={commit}
            onKeyDown={(event) => { if (event.key === 'Enter') commit() }}
          />
          <b>{param.unit}</b>
        </span>
      </span>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        disabled={busy}
        onChange={(event) => { setValue(Number(event.target.value)); setText(event.target.value) }}
        onPointerUp={() => void patchParam(param.name, value)}
        onKeyUp={() => void patchParam(param.name, value)}
      />
    </label>
  )
}

export function AgentDrawer() {
  const open = useAgent((s) => s.open)
  const busy = useAgent((s) => s.busy)
  const error = useAgent((s) => s.error)
  const connected = useAgent((s) => s.connected)
  const model = useAgent((s) => s.model)
  const draft = useAgent((s) => s.draft)
  const setDraft = useAgent((s) => s.setDraft)
  const send = useAgent((s) => s.send)
  const turn = useAgent((s) => s.turn)
  const history = useAgent((s) => s.history)
  const designDoc = useAgent((s) => s.designDoc)
  const loadDesign = useAgent((s) => s.loadDesign)
  const lastDelta = useAgent((s) => s.lastDelta)
  const lastSummary = useAgent((s) => s.lastSummary)
  const freezeResult = useAgent((s) => s.freezeResult)
  const confirmPatch = useAgent((s) => s.confirmPatch)
  const confirmPendingPatch = useAgent((s) => s.confirmPendingPatch)
  const clearConfirm = useAgent((s) => s.clearConfirm)
  const taskPlan = useAgent((s) => s.taskPlan)
  const requestPlan = useAgent((s) => s.requestPlan)
  const runTaskPlan = useAgent((s) => s.runTaskPlan)
  const undoDesign = useAgent((s) => s.undoDesign)
  const freezeDesign = useAgent((s) => s.freezeDesign)
  const whatifDesign = useAgent((s) => s.whatifDesign)
  const project = useAgent((s) => s.project)
  const analysis = useAgent((s) => s.analysis)
  const task = useAgent((s) => s.task)
  const toggle = useAgent((s) => s.toggle)
  const connect = useAgent((s) => s.connect)
  const approvePlan = useAgent((s) => s.approvePlan)
  const planLedger = useAgent((s) => s.planLedger)
  const lastPlan = useAgent((s) => s.lastPlan)
  const loadPlan = useAgent((s) => s.loadPlan)
  const decide = useAgent((s) => s.decide)
  const diagnosis = useAgent((s) => s.diagnosis)
  const diagnose = useAgent((s) => s.diagnose)
  const report = useAgent((s) => s.report)
  const generateReport = useAgent((s) => s.generateReport)
  const bundle = useAgent((s) => s.bundle)
  const exportPackage = useAgent((s) => s.exportPackage)
  const scriptDraft = useAgent((s) => s.scriptDraft)
  const setScriptDraft = useAgent((s) => s.setScriptDraft)
  const runScript = useAgent((s) => s.runScript)
  const script = useAgent((s) => s.script)
  const [showPlan, setShowPlan] = useState(false)
  const [showTrace, setShowTrace] = useState(false)
  const [showPython, setShowPython] = useState(false)
  const [whatifText, setWhatifText] = useState('')
  const zh = useLocale((s) => s.locale) === 'zh'
  const l = (cn: string, en: string) => (zh ? cn : en)

  useEffect(() => { if (open && !connected) void connect() }, [open, connected, connect])
  useEffect(() => {
    if (!open) return
    if (!designDoc && connected) void loadDesign()
    if (!planLedger && lastPlan) void loadPlan()
  }, [open, connected, designDoc, planLedger, lastPlan, loadDesign, loadPlan])
  useEffect(() => {
    if (!open || !project?.pending_approval) return
    const timer = setInterval(() => void useAgent.getState().refresh(), 1500)
    return () => clearInterval(timer)
  }, [open, project?.pending_approval])

  if (!open) return null

  const approval = project?.pending_approval ?? null
  const concepts: Concept[] = approval?.payload.concepts ?? project?.concepts ?? []
  const action = turn?.action
  const pending = turn?.pending
  const planSteps = planLedger?.tasks ?? (lastPlan?.steps ?? []).map((step, index) => ({
    id: `step-${index}`, name: step, status: 'pending', depends_on: [], note: '',
  }))
  const doneSteps = planSteps.filter((step) => step.status === 'done').length
  const constraints = designDoc?.constraints ?? project?.constraints_summary?.items ?? []
  const blocking = constraints.filter((item) => item.status !== 'satisfied')

  return (
    <section className="agent-drawer agent-vibe" data-testid="agent-drawer" aria-label={l('飞机设计 Agent', 'Aircraft design agent')}>
      <header className="agent-head">
        <span className="agent-title">{l('设计 Agent', 'Design agent')}</span>
        <span className={`agent-badge ${connected ? 'ok' : 'off'}`}>
          {busy ? l('正在计算…', 'working…') : connected ? l('就绪', 'ready') : l('未连接', 'offline')}
        </span>
        {model?.configured && <span className="agent-badge" data-testid="agent-model">{model.model}</span>}
        {task && <span className="agent-badge">{task.task_type} · {Math.round(task.progress * 100)}%</span>}
        <span className="agent-spacer" />
        <button className="ghost" data-testid="agent-undo" disabled={busy} onClick={() => void undoDesign()}>{l('撤销', 'Undo')}</button>
        <button className="ghost" data-testid="agent-freeze" disabled={busy} onClick={() => void freezeDesign()}>{l('冻结', 'Freeze')}</button>
        <button className="ghost" onClick={toggle} aria-label={l('收起', 'Collapse')}>✕</button>
      </header>

      <div className="agent-planbar">
        <button className="agent-plan-toggle" onClick={() => setShowPlan((value) => !value)} data-testid="agent-plan-toggle">
          {l('计划', 'Plan')}：{planSteps.length ? `${doneSteps}/${planSteps.length}` : l('尚未生成', 'none')}
          <span className="agent-caret">{showPlan ? '▾' : '▸'}</span>
        </button>
        {lastPlan && lastPlan.requires_approval === false && planSteps.length > 0 && doneSteps === 0 && (
          <button className="ghost" disabled={busy} onClick={() => void approvePlan()} data-testid="agent-plan-start">
            {l('开始', 'Start')}
          </button>
        )}
        {blocking.length > 0 && <span className="agent-badge warn">{l('阻塞', 'blocking')} {blocking.length}</span>}
      </div>
      {showPlan && planSteps.length > 0 && (
        <ol className="agent-plan-strip" data-testid="agent-plan-steps">
          {planSteps.map((step) => (
            <li key={step.id} className={`plan-${step.status}`}>
              <span className="plan-dot" aria-hidden="true" />
              {step.name}
              {step.status !== 'pending' ? <em> · {step.status}</em> : null}
            </li>
          ))}
        </ol>
      )}

      <div className="agent-body">
        <div className="agent-column agent-knobs">
          <h4 className="agent-label">{l('设计参数', 'Design parameters')}</h4>
          {(designDoc?.params ?? []).map((param) => <Knob key={param.name} param={param} />)}
          <div className="agent-constraints">
            {(constraints.length ? constraints : []).slice(0, 6).map((item) => (
              <span key={`${item.source}-${item.name}`} className={`agent-chip ${item.status}`}>
                {item.name} {item.measured ?? '—'}/{item.limit ?? '—'}
              </span>
            ))}
          </div>
          {!designDoc?.params?.length && (
            <p className="inspector-empty">{l('先说出设计目标，旋钮会从这里出现。', 'Describe the design first.')}</p>
          )}
        </div>

        <div className="agent-column agent-conversation">
          {history.length > 0 && (
            <div className="agent-history" data-testid="agent-history">
              {history.slice(-3).map((item) => (
                <span key={item.at} className="agent-history-item">{item.text}</span>
              ))}
            </div>
          )}

          {action && (
            <div className="agent-action" data-testid="agent-action">
              <span className={`agent-intent intent-${action.intent}`}>{action.intent}</span>
              <span>{action.reason || action.risk_reason}</span>
              <span className="agent-source">{action.source}</span>
              {action.risk !== 'auto' && <span className="agent-badge warn">{action.risk}</span>}
            </div>
          )}

          {lastDelta.length > 0 && (
            <div className="agent-block" data-testid="agent-delta">
              <h4>{l('改动结果', 'Change')} <span className="agent-source">{lastSummary}</span></h4>
              <table className="agent-delta-table">
                <thead><tr><th>{l('指标', 'Metric')}</th><th>{l('之前', 'Before')}</th><th>{l('之后', 'After')}</th><th>Δ</th></tr></thead>
                <tbody>
                  {lastDelta.map((row) => (
                    <tr key={row.metric} className={row.direction}>
                      <td>{row.label}</td>
                      <td>{fmtNumber(row.before)} {row.unit}</td>
                      <td>{fmtNumber(row.after)} {row.unit}</td>
                      <td>{row.delta !== null ? `${row.delta > 0 ? '+' : ''}${fmtNumber(row.delta)}` : '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}

          {turn?.answer && (
            <div className="agent-block" data-testid="agent-answer">
              <h4>{l('回答', 'Answer')}</h4>
              <p>{turn.answer.answer}</p>
              {turn.answer.warnings.map((warning) => <div key={warning} className="agent-warning">{warning}</div>)}
              <button className="ghost" onClick={() => setShowTrace((value) => !value)}>{l('调用轨迹', 'Trace')}</button>
              {showTrace && (
                <ul className="agent-trace">
                  {turn.answer.trace.map((item) => (
                    <li key={item.tool}><code>{item.tool}</code> · {item.api_calls.join(', ')} · {item.duration_ms ?? '—'} ms</li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {taskPlan && (
            <div className="agent-block" data-testid="agent-task-plan">
              <h4>{l('计划', 'Plan')} · {taskPlan.goal}</h4>
              <ol className="agent-plan-list">
                {taskPlan.steps.map((step) => (
                  <li key={step.id} className={`plan-${step.status}`}>
                    <span className="plan-dot" aria-hidden="true" />
                    {step.description} <em>· {step.status}</em>
                  </li>
                ))}
              </ol>
              {taskPlan.steps.map((step) => {
                if (step.tool !== 'optimize' || !step.result) return null
                const best = step.result.best as { param: string; value: number; endurance_h?: number } | undefined
                return best ? (
                  <p key={`${step.id}-best`} className="agent-note">
                    {l('最优', 'Best')}：{best.param} = {best.value}
                    {best.endurance_h !== undefined ? ` · 续航 ${best.endurance_h} h` : ''}
                  </p>
                ) : null
              })}
              <div className="agent-actions">
                <button className="primary" disabled={busy} onClick={() => void runTaskPlan(false)}>{l('运行', 'Run')}</button>
                <button className="ghost" disabled={busy} onClick={() => void runTaskPlan(true)}>{l('运行并采用最优', 'Run and apply')}</button>
              </div>
            </div>
          )}
          {confirmPatch && (
            <div className="agent-block agent-confirm" data-testid="agent-confirm-patch">
              <h4>{l('确认结构改动', 'Confirm structural change')}</h4>
              <p>{confirmPatch.changes.map((change) => `${change.name} → ${change.new}`).join('；')}</p>
              <div className="agent-actions">
                <button className="primary" disabled={busy} onClick={() => void confirmPendingPatch()}>{l('应用', 'Apply')}</button>
                <button className="ghost" onClick={clearConfirm}>{l('取消', 'Cancel')}</button>
              </div>
            </div>
          )}
          {pending && (
            <div className="agent-block agent-confirm" data-testid="agent-confirm">
              <h4>{l('需要确认', 'Confirm')}</h4>
              <p>{pending.text}</p>
              <div className="agent-actions">
                <button className="primary" disabled={busy} onClick={() => {
                  const text = pending.changes.map((change) => `${change.name} ${change.new}`).join('，')
                  void send(`${l('确认修改', 'confirm')}：${text}`)
                }}>{l('确认修改', 'Confirm')}</button>
                <button className="ghost" onClick={() => void undoDesign()}>{l('撤销', 'Undo')}</button>
              </div>
            </div>
          )}

          {(turn?.freeze || freezeResult) && (
            <div className={`agent-block ${(freezeResult?.frozen ?? turn?.freeze?.frozen) ? 'agent-ok' : 'agent-blocked'}`} data-testid="agent-freeze-result">
              <h4>{(freezeResult?.frozen ?? turn?.freeze?.frozen) ? l('已冻结', 'Frozen') : l('不能冻结', 'Not frozen')}</h4>
              <p>{freezeResult?.summary ?? turn?.freeze?.summary}</p>
            </div>
          )}

          {approval && (
            <div className="agent-block agent-approval" data-testid="agent-approval">
              <h4>{approval.summary}</h4>
              {concepts.map((concept) => (
                <div key={concept.id} className="agent-concept">
                  <div className="agent-concept-name">{concept.name}</div>
                  <div className="agent-concept-meta">
                    {concept.screening.estimated_mass_kg ? `${concept.screening.estimated_mass_kg} kg` : '—'} · {concept.screening.endurance_h ? `${concept.screening.endurance_h} h` : '—'}
                  </div>
                  <button className="primary" disabled={busy} onClick={() => void decide(concept)}>{l('采用', 'Use')}</button>
                </div>
              ))}
            </div>
          )}

          {diagnosis && (
            <div className="agent-block" data-testid="agent-diagnosis">
              <h4>{l('诊断', 'Diagnosis')} <span className="agent-source">{diagnosis.source}</span></h4>
              <p>{diagnosis.summary}</p>
              {diagnosis.repairs.map((repair) => (
                <div key={repair.id} className="agent-concept">
                  <div className="agent-concept-name">{repair.label}</div>
                  <div className="agent-concept-meta">{repair.expected_effect}</div>
                </div>
              ))}
            </div>
          )}

          {report && (
            <div className="agent-block" data-testid="agent-report-result">
              <h4>{l('报告', 'Report')} <span className="agent-source">{report.summary_source}</span></h4>
              <p>{report.summary}</p>
              <div className="agent-actions">
                <a className="agent-link" href={agentApi.artifactUrl(report.artifact_id)} target="_blank" rel="noreferrer">{l('HTML', 'HTML')}</a>
                {report.pdf_artifact_id && <a className="agent-link" href={agentApi.artifactUrl(report.pdf_artifact_id)} target="_blank" rel="noreferrer">PDF</a>}
              </div>
            </div>
          )}

          {bundle && (
            <div className="agent-block" data-testid="agent-package-result">
              <h4>{l('设计包', 'Package')}</h4>
              <a className="agent-link" href={agentApi.artifactUrl(bundle.artifact_id)} target="_blank" rel="noreferrer">{l('下载 ZIP', 'Download ZIP')}</a>
            </div>
          )}

          {showPython && (
            <div className="agent-block" data-testid="agent-python">
              <h4>{l('Python（页面会话）', 'Python (page session)')}</h4>
              <textarea className="agent-script" value={scriptDraft} onChange={(event) => setScriptDraft(event.target.value)} rows={5} />
              <div className="agent-actions">
                <button className="ghost" disabled={busy || !scriptDraft.trim()} onClick={() => void runScript(scriptDraft, false)}>{l('运行（只读）', 'Run (read)')}</button>
                <button className="ghost" disabled={busy || !scriptDraft.trim()} onClick={() => void runScript(scriptDraft, true)}>{l('批准写入', 'Approve write')}</button>
              </div>
              {script && <pre className="agent-code-out">{script.result?.ok ? script.result.stdout : script.result?.error ?? script.effects.reason}</pre>}
            </div>
          )}

          {analysis?.ambiguities?.length ? (
            <div className="agent-block">
              <h4>{l('需要澄清', 'Ambiguities')}</h4>
              <ul>{analysis.ambiguities.map((item) => <li key={item}>{item}</li>)}</ul>
            </div>
          ) : null}
        </div>
      </div>

      {error && <div className="agent-error" data-testid="agent-error">{error}</div>}

      <footer className="agent-footer">
        <input
          className="agent-input"
          data-testid="agent-input"
          value={draft}
          placeholder={l('说一句话，或拖上面的旋钮：把巡航降到 45 / 如果续航 4 小时呢 / 冻结', 'Say it, or drag a knob: lower cruise to 45 / what if endurance is 4 h / freeze')}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && !event.shiftKey) {
              event.preventDefault()
              void send(draft)
              setDraft('')
            }
          }}
        />
        <button className="primary" data-testid="agent-send" disabled={busy || !draft.trim()} onClick={() => { void send(draft); setDraft('') }}>
          {l('发送', 'Send')}
        </button>
        <input
          className="agent-input agent-whatif-input"
          data-testid="agent-whatif-input"
          value={whatifText}
          placeholder={l('如果续航 4 小时？', 'What if endurance is 4 h?')}
          onChange={(event) => setWhatifText(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && whatifText.trim()) {
              event.preventDefault()
              void whatifDesign({ endurance: Number((whatifText.match(/[\d.]+/) ?? ['0'])[0]) })
              setWhatifText('')
            }
          }}
        />
        <button className="ghost" data-testid="agent-more" onClick={() => setShowPython((value) => !value)}>Python</button>
        <button className="ghost" data-testid="agent-plan-request" disabled={busy || !draft.trim()} onClick={() => void requestPlan(draft)}>{l('计划', 'Plan')}</button>
        <button className="ghost" data-testid="agent-diagnose" disabled={busy} onClick={() => void diagnose()}>{l('诊断', 'Diagnose')}</button>
        <button className="ghost" data-testid="agent-report" disabled={busy} onClick={() => void generateReport()}>{l('报告', 'Report')}</button>
        <button className="ghost" data-testid="agent-package" disabled={busy} onClick={() => void exportPackage()}>{l('设计包', 'Package')}</button>
      </footer>
    </section>
  )
}
