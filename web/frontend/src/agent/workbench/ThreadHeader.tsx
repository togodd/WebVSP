import { CadIcon } from './CadIcon'
import { ThreadHistoryPopover } from './ThreadHistoryPopover'
import { reconnectAgentBridge } from '../bridge'
import type { AgentThreadController } from './useAgentThread'

export function ThreadHeader({ controller }: { controller: AgentThreadController }) {
  const { l, connected, connect, thread, newThread, view, setView, proposedCount, busy } = controller
  const tabs = [['chat', l('对话', 'Chat')], ['trace', 'Trace'], ['resources', l('资料', 'Resources')]] as const
  return <header className="wb-head wb-cad-head" data-testid="wb-cad-header">
    <ThreadHistoryPopover controller={controller} />
    <button type="button" className="wb-icon" data-testid="wb-new-thread" disabled={!connected || busy}
      title={l('新会话', 'New thread')} aria-label={l('新会话', 'New thread')} onClick={() => void newThread()}>
      <CadIcon name="plus" />
    </button>
    <div className="wb-head-spacer" />
    {!connected && <button type="button" className="wb-reconnect" onClick={() => {
      reconnectAgentBridge()
      void connect()
    }}>{l('离线 · 重连', 'Offline · Retry')}</button>}
    <nav className="wb-cad-seg" aria-label={l('工作台导航', 'Workbench views')}>
      {tabs.map(([id, label]) => <button type="button" key={id} aria-pressed={view === id}
        data-testid={`wb-nav-${id}`} onClick={() => setView(id)}>
        {label}
        {id === 'resources' && proposedCount > 0 && <span className="wb-memory-badge" data-testid="wb-memory-badge">{proposedCount}</span>}
      </button>)}
    </nav>
    <button type="button" className="wb-icon" data-testid="wb-nav-settings" aria-pressed={view === 'settings'}
      title={l('设置', 'Settings')} aria-label={l('设置', 'Settings')} onClick={() => setView('settings')}>
      <CadIcon name="settings" />
    </button>
    {thread && ['paused', 'failed', 'waiting_browser'].includes(thread.status) && <button type="button"
      className="wb-reconnect" data-testid="wb-resume" onClick={() => void controller.resumeRun()}>{l('继续', 'Resume')}</button>}
  </header>
}
