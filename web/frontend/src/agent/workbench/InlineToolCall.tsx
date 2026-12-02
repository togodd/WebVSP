import { useEffect, useState } from 'react'
import { restoreAgentWorkspaceBatch } from '../workspaceBridge'
import type { ToolRecord } from './transcript'
import { parseSolverProgress, solverProgressText } from './solverProgress'

type Localize = (chinese: string, english: string) => string

const toolLabels: ReadonlyMap<string, readonly [string, string]> = new Map([
  ['vsp_inspect', ['检查原生模型', 'Inspect native model']],
  ['vsp_compare', ['对比工程证据', 'Compare engineering evidence']],
  ['vsp_base', ['冻结设计基线', 'Freeze design base']],
  ['vsp_design', ['构建候选构型', 'Build candidate design']],
  ['flight_mechanics', ['飞行力学与任务闭合', 'Flight mechanics and mission']],
  ['engineering_math', ['大气与工程计算', 'Atmosphere and engineering math']],
  ['workspace', ['管理设计工作区', 'Manage design workspace']],
  ['knowledge', ['查阅工程方法和资料', 'Read engineering methods and sources']],
  ['task_update', ['更新设计任务', 'Update design task']],
  ['vsp_render', ['渲染工程四视图', 'Render engineering views']],
  ['vsp_study', ['执行有界设计探索', 'Run bounded design study']],
  ['vsp_trim', ['求解控制面配平', 'Solve control trim']],
  ['vsp_job_control', ['检索分析作业', 'Find analysis runs']],
  ['aircraft_sizing', ['尺寸与任务闭合', 'Size aircraft and mission']],
  ['vsp_apply_live', ['应用候选模型', 'Apply candidate model']],
  ['workspace_io', ['读写工作区', 'Read/write workspace']],
  ['workspace_manage', ['管理工作区', 'Manage workspace']],
  ['knowledge_skill', ['查阅工程方法', 'Read engineering methods']],
  ['task_workbench', ['更新设计任务', 'Update design task']],
  ['vsp_analyze', ['运行原生工程分析', 'Run native engineering analysis']],
  ['vsp_render_views', ['渲染工程四视图', 'Render engineering views']],
  ['vsp_python', ['构建原生 Python 候选', 'Build native Python candidate']],
  ['vsp_design_study', ['执行约束优化', 'Run constrained study']],
  ['vsp_trim_solve', ['求解控制面配平', 'Solve control trim']],
  ['artifact_get', ['读取工程产物', 'Read engineering artifact']],
  ['workspace_save_candidate', ['保存候选模型', 'Save candidate model']],
  ['vsp_dynamic_modes', ['分析动态模态', 'Analyse dynamic modes']],
  ['atmosphere', ['计算大气条件', 'Calculate atmosphere']],
  ['calculate', ['工程计算', 'Engineering calculation']],
  ['ask_user', ['确认设计需求', 'Confirm design requirements']],
  ['model.inspect', ['读取模型', 'Read model']],
  ['model.read_params', ['读取几何参数', 'Read geometry parameters']],
  ['model_inspect', ['读取模型', 'Read model']],
  ['geometry_inspect', ['读取几何参数', 'Read geometry parameters']],
  ['workspace_list', ['查看工作区', 'List workspace']],
  ['workspace_plan_change', ['检查清理范围', 'Check cleanup scope']],
  ['workspace_apply_change', ['移至回收站', 'Move to trash']],
  ['workspace_restore', ['恢复文件', 'Restore files']],
  ['analysis_submit', ['提交迎角扫描', 'Start alpha sweep']],
  ['analysis_get_run', ['读取作业结果', 'Read analysis result']],
  ['evidence_verify', ['核验证据', 'Verify evidence']],
])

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
  const tool = text(request?.tool) || text(result?.tool) || l('工具', 'Tool')
  const label = toolLabels.get(tool)
  const name = label ? l(...label) : tool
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
  const solverText = solverProgressText(solverProgress)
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
