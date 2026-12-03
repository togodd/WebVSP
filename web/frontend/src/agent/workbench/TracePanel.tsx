import { useEffect, useMemo, useState } from 'react'
import { agent3, type ThreadTrace, type TraceKind, type TraceStep } from './api3'
import { filterTrace, mergeTrace } from './trace'
import { toolStage } from './toolTrail'
import type { AgentThreadController } from './useAgentThread'

type Localize = (zh: string, en: string) => string
const types = [
  ['all', '全部', 'All'], ['llm', '模型', 'LLM'], ['tool', '工具', 'Tool'],
  ['solver', '求解器', 'Solver'], ['guard', '审批', 'Guard'], ['error', '异常', 'Error'],
] as const
const stepLabels: Record<TraceKind, [string, string]> = {
  llm: ['模型', 'LLM'],
  tool: ['工具', 'TOOL'],
  solver: ['求解', 'SOLVER'],
  guard: ['权限', 'GUARD'],
  error: ['异常', 'ERROR'],
}
const duration = (ms: number) => ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(2)} s`

function PayloadInspector({ step, l }: { step: TraceStep; l: Localize }) {
  const [tab, select] = useState<'input' | 'output' | 'raw'>('input')
  const [copied, setCopied] = useState(false)
  const [copyError, setCopyError] = useState(false)
  const payload = JSON.stringify(tab === 'raw' ? step : step[tab], null, 2)
  return <div className="wb-trace-payload" data-testid="wb-trace-payload">
    <div className="wb-trace-controls">
      {([['input', '输入', 'Input'], ['output', '输出', 'Output'], ['raw', '原始 JSON', 'Raw JSON']] as const).map(([id, zh, en]) =>
        <button type="button" key={id} className="wb-ghost" aria-pressed={tab === id}
          onClick={() => { select(id); setCopied(false); setCopyError(false) }}>{l(zh, en)}</button>)}
      <span className="wb-head-spacer" />
      <button type="button" className="wb-ghost" onClick={() => {
        if (!navigator.clipboard) { setCopyError(true); return }
        void navigator.clipboard.writeText(payload).then(() => setCopied(true)).catch(() => setCopyError(true))
      }}>{copied ? l('已复制', 'Copied') : copyError ? l('复制失败', 'Copy failed') : l('复制', 'Copy')}</button>
    </div>
    <pre>{payload}</pre>
  </div>
}

export function TracePanel({ controller }: { controller: AgentThreadController }) {
  const { thread, events, l } = controller
  const id = thread?.id
  const [saved, setSaved] = useState<ThreadTrace>()
  const [loadError, setLoadError] = useState('')
  const [filter, setFilter] = useState<TraceKind | 'all'>('all')
  const [latest, setLatest] = useState(false)
  const [openStep, setOpenStep] = useState<string>()
  useEffect(() => {
    if (!id) return
    let active = true
    void agent3.trace(id).then(trace => {
      if (active) { setSaved(trace); setLoadError('') }
    }).catch(() => { if (active) setLoadError(id) })
    return () => { active = false }
  }, [id])
  const trace = useMemo(() => mergeTrace(id ?? '', saved, events), [id, saved, events])
  const turns = filterTrace(trace, filter, latest)
  const { summary } = trace
  const maximum = Math.max(1, ...turns.map(turn => turn.steps.reduce((peak, step) => Math.max(peak, step.duration_ms), 0)))
  const exportTrace = () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify(trace, null, 2)], { type: 'application/json' }))
    const link = document.createElement('a')
    link.href = url
    link.download = `webvsp-trace-${id}.json`
    link.click()
    window.setTimeout(() => URL.revokeObjectURL(url), 0)
  }
  return <div className="wb-resource wb-trace" data-testid="wb-trace-panel">
    <dl className="wb-trace-metrics" data-testid="wb-trace-telemetry">
      <div><dt>{l('耗时', 'Time')}</dt><dd>{duration(summary.total_duration_ms)}</dd></div>
      <div><dt>{l('步骤', 'Steps')}</dt><dd>{summary.step_count}</dd></div>
      <div title={l(`输入 ${summary.prompt_tokens} / 输出 ${summary.completion_tokens}`,
        `Input ${summary.prompt_tokens} / Output ${summary.completion_tokens}`)}>
        <dt>{l('Token 用量', 'Tokens')}</dt><dd>{(summary.prompt_tokens + summary.completion_tokens).toLocaleString()}</dd>
      </div>
      <div><dt>{l('缓存命中', 'Cache hit')}</dt><dd className="wb-trace-hit">{(summary.cache_hit_rate * 100).toFixed(0)}%</dd></div>
    </dl>
    <div className="wb-trace-controls" aria-label={l('轨迹筛选', 'Trace filters')}>
      {types.map(([kind, zh, en]) => <button type="button" key={kind} className="wb-ghost"
        data-testid={`wb-trace-filter-${kind}`} aria-pressed={filter === kind}
        onClick={() => setFilter(kind)}>{l(zh, en)}</button>)}
      <span className="wb-head-spacer" />
      <button type="button" className="wb-ghost" data-testid="wb-trace-latest" aria-pressed={latest}
        onClick={() => setLatest(!latest)}>{latest ? l('仅本轮', 'Latest turn') : l('全部轮次', 'All turns')}</button>
      <button type="button" className="wb-ghost" data-testid="wb-trace-export" disabled={!id || !trace.turns.length}
        onClick={exportTrace}>{l('导出 JSON', 'Export JSON')}</button>
    </div>
    {loadError === id && <p className="wb-error" role="status">{l('轨迹加载失败', 'Trace load failed')}</p>}
    {!turns.some(turn => turn.steps.length) && <p className="wb-empty">{l('暂无执行轨迹', 'No trace yet')}</p>}
    {turns.filter(turn => turn.steps.length).map(turn => <section className="wb-trace-turn" key={turn.index}>
      <header><b>{l(`第 ${turn.index} 轮`, `Turn #${turn.index}`)}</b><span title={turn.user_text}>{turn.user_text}</span><code>{duration(turn.duration_ms)}</code></header>
      <ol>{turn.steps.map(step => <li key={step.id} className="wb-trace-step" data-kind={step.kind} data-status={step.status}>
        <button type="button" aria-expanded={openStep === step.id} data-testid="wb-trace-step"
          onClick={() => setOpenStep(openStep === step.id ? undefined : step.id)}>
          <span className="wb-trace-kind">{l(...stepLabels[step.kind])}</span>
          <span className="wb-trace-title">{step.tool ? toolStage(step.tool, l) : step.title}</span>
          <code>{step.status === 'running' ? '…' : duration(step.duration_ms)}</code>
          <meter min={0} max={maximum} value={step.duration_ms} aria-label={l('相对耗时', 'Relative duration')} />
        </button>
        {openStep === step.id && <PayloadInspector step={step} l={l} />}
      </li>)}</ol>
    </section>)}
  </div>
}
