import { useState } from 'react'
import { InlineToolCall } from './InlineToolCall'
import type { ToolRecord } from './transcript'
import { toolName, toolStage } from './toolTrail'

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
  const categories = [...new Set(records.map(record => toolStage(toolName(record), l)))]
  const stages = categories.join(l('、', ', '))
  const duration = records.reduce((sum, record) => sum + (typeof record.result?.payload.duration_ms === 'number'
    ? record.result.payload.duration_ms : 0), 0)
  return <details className="wb-light-tools" open={open} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>
      <span className="wb-disclosure" aria-hidden="true" />
      <span title={stages}>{stages}</span>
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
