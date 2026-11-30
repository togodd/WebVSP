import { useState } from 'react'
import { InlineToolCall } from './InlineToolCall'
import type { ToolRecord } from './transcript'

type Localize = (chinese: string, english: string) => string

export function CollapsedToolGroup({ records, ended, l, projectId, onOpen, onWorkspace }: {
  records: ToolRecord[]
  ended: boolean
  l: Localize
  projectId?: string | null
  onOpen: () => void
  onWorkspace?: () => void
}) {
  const [open, setOpen] = useState(false)
  const tools = new Set(records.map(record => String(record.call?.payload.tool ?? record.result?.payload.tool ?? '')))
  const categories = [
    tools.has('calculate') || tools.has('atmosphere') ? l('需求核算', 'requirements') : '',
    tools.has('vsp_inspect') ? l('模型核对', 'model review') : '',
    tools.has('vsp_base') ? l('基线准备', 'baseline setup') : '',
    tools.has('knowledge_skill') ? l('工程方法', 'engineering methods') : '',
    tools.has('task_workbench') ? l('任务记录', 'task state') : '',
  ].filter(Boolean)
  const duration = records.reduce((sum, record) => sum + (typeof record.result?.payload.duration_ms === 'number'
    ? record.result.payload.duration_ms : 0), 0)
  return <details className="wb-light-tools" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>
      <span className="wb-disclosure" aria-hidden="true" />
      <span>{l(`已完成${categories.join('、') || '前置准备'}`, `Completed ${categories.join(', ') || 'preparation'}`)}</span>
      <small>{l(`${records.length} 步`, `${records.length} steps`)}{duration > 0 ? ` · ${duration < 1000 ? `${Math.round(duration)} ms` : `${(duration/1000).toFixed(1)} s`}` : ''}</small>
    </summary>
    {open && <div className="wb-light-tools-body">{records.map(record => <InlineToolCall
      key={record.call?.seq ?? record.result?.seq}
      record={record}
      ended={ended}
      l={l}
      projectId={projectId}
      onOpen={onOpen}
      onWorkspace={onWorkspace}
    />)}</div>}
  </details>
}
