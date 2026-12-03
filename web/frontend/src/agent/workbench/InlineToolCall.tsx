import { useEffect, useState } from 'react'
import { restoreAgentWorkspaceBatch } from '../workspaceBridge'
import type { ToolRecord } from './transcript'
import { parseSolverProgress, solverProgressText } from './solverProgress'
import { toolName, toolStage } from './toolTrail'

type Localize = (chinese: string, english: string) => string

const text = (value: unknown) => typeof value === 'string' ? value : ''

export function InlineToolCall({ record, ended, l, onOpen, projectId, onWorkspace }: {
  record: ToolRecord; ended: boolean; l: Localize; onOpen: () => void; projectId?: string | null; onWorkspace?: () => void
}) {
  const [open, setOpen] = useState(false)
  const [undo, setUndo] = useState({ busy: false, restored: false, message: '' })
  const [elapsed, setElapsed] = useState(0)
  useEffect(() => {
    if (record.result || ended || !record.call) return
    const start = Date.parse(record.call.created_at)
    const update = () => setElapsed(Number.isFinite(start) ? Math.max(0, Math.floor((Date.now()-start)/1000)) : 0)
    update()
    const timer = setInterval(update, 1000)
    return () => clearInterval(timer)
  }, [record.call, record.result, ended])
  const request = record.call?.payload
  const result = record.result?.payload
  const tool = toolName(record) || l('工具', 'Tool')
  const name = toolStage(tool, l)
  const failed = result?.ok === false
  const summary = text(result?.summary)
  const error = text(result?.error)
  const status = failed ? l('失败', 'Failed')
    : result?.ok === true ? l('成功', 'Succeeded')
    : result ? l('已返回', 'Returned')
    : ended ? l('无结果', 'No result') : l('进行中', 'Running')
  const inlineSummary = summary || error
  const rawArgs = request?.args
  const args = rawArgs && typeof rawArgs === 'object' && !Array.isArray(rawArgs)
    ? Object.fromEntries(Object.entries(rawArgs).filter(([key]) => !key.startsWith('__')))
    : rawArgs
  const duration = result?.duration_ms
  const data = result?.data as Record<string, unknown> | undefined
  const receiptId = text(data?.receipt_id)
  const workspaceId = text(data?.workspace_id)
  const canUndo = tool === 'workspace_apply_change' && result?.ok === true && data?.effect_state === 'committed' && data?.receipt_state === 'trashed' && projectId && receiptId && workspaceId
  const stage = text(record.progress?.payload.stage)
  const solverProgress = parseSolverProgress(record.progress?.payload.detail)
  const solverText = solverProgressText(solverProgress, l)
  const solving = !result && !ended && (stage === 'solver' || stage === 'solver_output')
  const stageLabels: Record<string, string> = { loading: l('加载原生引擎', 'Loading native engine'), model: l('模型已载入', 'Model loaded'), solver: l('求解器运行中', 'Solver running'), solver_output: l('求解器输出', 'Solver output') }
  async function restore() {
    if (!projectId || undo.busy) return
    setUndo({ busy: true, restored: false, message: '' })
    try {
      const restored = await restoreAgentWorkspaceBatch(projectId, workspaceId, receiptId)
      setUndo({ busy: false, restored: restored.receipt_state === 'restored' && restored.effect_state !== 'unknown', message: restored.summary })
    } catch (error) {
      setUndo({ busy: false, restored: false, message: error instanceof Error ? error.message : String(error) })
    }
  }
  return <><details className="wb-tool" data-testid="wb-tool" data-tool={tool} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary className="wb-inline-summary" title={[name, status, inlineSummary].filter(Boolean).join(' · ')}>
      <span className="wb-disclosure" aria-hidden="true" />
      <span className="wb-tool-name">{name}</span>
      <span className={`wb-tool-status${failed ? ' failed' : ''}`}>{status}{!result && !ended && elapsed > 0 ? ` · ${elapsed}s` : ''}</span>
      {inlineSummary && <span className="wb-tool-meta">{inlineSummary}</span>}
    </summary>
    {open && <div className="wb-tool-body">
      {name !== tool && <code className="wb-tool-id">{tool}</code>}
      {args != null && <div>
        <span>{l('参数', 'Arguments')}</span>
        <pre tabIndex={0}>{JSON.stringify(args)}</pre>
      </div>}
      {summary && <div>{summary}</div>}
      {error && error !== summary && <div className="wb-tool-error">{error}</div>}
      {result?.data != null && <div>
        <span>{l('结果', 'Result')}</span>
        <pre tabIndex={0}>{JSON.stringify(result.data, null, 2)}</pre>
      </div>}
      {typeof duration === 'number' && <div>{l('耗时', 'Duration')} · {duration} ms</div>}
      <button type="button" className="wb-link" onClick={onOpen}>{l('查看执行凭据', 'View activity')}</button>
    </div>}
  </details>
  {!result && !ended && stage && <div className={solving ? 'wb-solver-stream' : 'wb-native-progress'} role="status">
    {solving && <div className="wb-solver-stream-head"><b>{l('VSPAERO 求解中', 'VSPAERO solving')}</b>
      <span>{typeof record.progress?.payload.solver_launches === 'number'
        ? `${l('求解次数', 'Solves')} ${record.progress.payload.solver_launches}`
        : l('原生实时输出', 'Live native output')}</span></div>}
    <div className={solving ? 'wb-solver-stream-detail' : ''}>
      {stage === 'solver_output' && solverText ? solverText : stageLabels[stage] ?? stage}
      {!solving && typeof record.progress?.payload.solver_launches === 'number'
        ? ` · ${l('求解次数', 'Solves')} ${record.progress.payload.solver_launches}` : ''}
    </div>
    {typeof record.progress?.payload.detail === 'string' && !solverText && <small>{record.progress.payload.detail}</small>}
  </div>}
  {canUndo && <div className="wb-tool-body wb-receipt-actions">
    {!undo.restored && <button type="button" className="wb-link" disabled={undo.busy} onClick={() => void restore()}>{l('撤销清理', 'Undo cleanup')}</button>}
    {onWorkspace && <button type="button" className="wb-link" onClick={onWorkspace}>{l('查看工作区', 'View workspace')}</button>}
    {undo.message && <div role="status">{undo.message}</div>}
  </div>}
  </>
}
