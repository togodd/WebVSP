import { useState } from 'react'
import { restoreAgentWorkspaceBatch } from '../workspaceBridge'
import type { ToolRecord } from './transcript'
import { EngineeringEvidence } from './EngineeringEvidence'

type Localize = (chinese: string, english: string) => string

const toolLabels: ReadonlyMap<string, readonly [string, string]> = new Map([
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
      <span className={`wb-tool-status${failed ? ' failed' : ''}`}>{status}</span>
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
      {projectId && data && <EngineeringEvidence data={data} projectId={projectId} />}
      {result?.data != null && <div>
        <span>{l('结果', 'Result')}</span>
        <pre tabIndex={0}>{JSON.stringify(result.data, null, 2)}</pre>
      </div>}
      {typeof duration === 'number' && <div>{l('耗时', 'Duration')} · {duration} ms</div>}
      <button type="button" className="wb-link" onClick={onOpen}>{l('查看执行凭据', 'View activity')}</button>
    </div>}
  </details>
  {canUndo && <div className="wb-tool-body wb-receipt-actions">
    {!undo.restored && <button type="button" className="wb-link" disabled={undo.busy} onClick={() => void restore()}>{l('撤销清理', 'Undo cleanup')}</button>}
    {onWorkspace && <button type="button" className="wb-link" onClick={onWorkspace}>{l('查看工作区', 'View workspace')}</button>}
    {undo.message && <div role="status">{undo.message}</div>}
  </div>}
  </>
}
