import { useState } from 'react'
import type { A3Task } from './api3'

type Copy = (cn: string, en: string) => string

export function TaskProgress({ task, l, onPause, onResume, onStop, compact = false }: {
  task: A3Task
  l: Copy
  onPause?: () => void
  onResume?: () => void
  onStop?: () => void
  /** Docked above the composer: status only; the objective text already lives in the transcript. */
  compact?: boolean
}) {
  const [collapsed, setCollapsed] = useState(false)
  const completed = task.stages.filter(stage => stage.status === 'completed').length
  const inProgress = task.stages.filter(stage => stage.status === 'in_progress').length
  const pending = task.stages.length - completed - inProgress
  const percent = task.stages.length ? Math.round(completed / task.stages.length * 100) : 0
  const active = task.status === 'active' || task.status === 'running' || task.status === 'in_progress'
  const paused = task.status === 'paused' || task.status === 'task_suspended' || task.status === 'waiting_browser'
  const statusLabel: Record<string, string> = { queued:l('排队中','Queued'), idle:l('空闲','Idle'), active:l('进行中','Active'), running:l('进行中','Running'), completed:l('已完成','Completed'), paused:l('已暂停','Paused'), stopped:l('已停止','Stopped'), blocked:l('待处理','Blocked'), waiting_question:l('等待回答','Waiting for answer'), waiting_browser:l('等待浏览器连接','Waiting for browser') }
  return <section className="wb-task" aria-label={l('任务进度', 'Task progress')} data-testid="task-progress">
    <div className="wb-task-head">
      <div className="wb-task-title"><span className={`wb-task-dot ${active ? 'active' : paused ? 'paused' : task.status === 'completed' ? 'done' : ''}`} aria-hidden="true" /><div>
        {compact ? null : <b>{task.objective}</b>}
        <span className="wb-task-status">{statusLabel[task.status] ?? task.status} · {completed}/{task.stages.length}</span>
      </div></div>
      <div className="wb-task-controls">
        {active && onPause && <button type="button" className="wb-ghost" onClick={onPause}>{l('暂停', 'Pause')}</button>}
        {paused && onResume && <button type="button" className="wb-primary" onClick={onResume}>{l('继续', 'Resume')}</button>}
        {(active || paused) && onStop && <button type="button" className="wb-ghost" onClick={onStop}>{l('停止', 'Stop')}</button>}
        <button type="button" className="wb-task-fold" data-testid="task-fold" aria-expanded={!collapsed}
          aria-label={collapsed ? l('展开待办', 'Show to-dos') : l('收起待办', 'Collapse to-dos')}
          title={collapsed ? l('展开待办', 'Show to-dos') : l('收起待办', 'Collapse to-dos')}
          onClick={() => setCollapsed(value => !value)}>
          <svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" strokeWidth="1.6"
            strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d={collapsed ? 'M4 10l4-4 4 4' : 'M4 6l4 4 4-4'} />
          </svg>
        </button>
      </div>
    </div>
    {collapsed ? null : <>
    <div className="wb-task-todos" data-testid="task-todos">
      <div className="wb-task-todos-head">
        <b>{l('To-dos', 'To-dos')}</b>
        <span className="wb-task-todos-counts">
          {l(`${completed} 已完成 · ${inProgress} 进行中 · ${pending} 待办`,
             `${completed} completed · ${inProgress} in progress · ${pending} pending`)}
        </span>
        <span className="wb-task-todos-percent">{percent}%</span>
      </div>
      <div className="wb-task-todos-track" role="progressbar" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}><i style={{ width: `${percent}%` }} /></div>
    </div>
    <ol className="wb-task-stages" data-testid="task-stages">
      {task.stages.map((stage, index) => <li key={`${index}-${stage.content}`} className={`is-${stage.status}`}>
        <span className="wb-task-stage-icon" aria-hidden="true">{stage.status === 'completed' ? '✓' : stage.status === 'in_progress' ? '•' : '○'}</span>
        <span>{stage.content}</span>
      </li>)}
    </ol>
    </>}
  </section>
}
