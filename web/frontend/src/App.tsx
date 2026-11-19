import { useEffect, useRef, useState } from 'react'
import { connectEvents } from './api/client'
import { startAutosave } from './api/autosave'
import type { ServerEvent } from './api/types'
import { useBlenderKeys } from './mirror/blenderKeys'
import { DeleteConfirm } from './mirror/DeleteConfirm'
import { DialogHost } from './mirror/Dialogs'
import { useMirror } from './mirror/store'
import type { MDialog, MirrorMsg, MWidget, MWindow } from './mirror/types'
import { SidePanel, usePanelHeight, ViewerOverlay } from './mirror/Dock'
import { FloatingWindow, MirrorMenuBar } from './mirror/Window'
import { t, useLocale, useLocaleLang } from './i18n'
import { LanguageSwitch } from './i18n/LanguageSwitch'
import { useStore } from './store'
import { Viewport } from './viewport/Viewport'
import { ResultsViewer } from './viewer/ResultsViewer'
import { PythonConsole } from './console/PythonConsole'
import { WorkspacePanel } from './workspace/WorkspacePanel'
import { useWorkspaceFiles } from './workspace/store'
import { useModelAssociation } from './workspace/modelAssociation'
import { useConsole } from './console/consoleStore'
import { WasmToolbar } from './WasmToolbar'
import { AgentWorkbench } from './agent/workbench/Workbench'
import { EngineeringInspector } from './agent/EngineeringInspector'
import { useAgent } from './agent/store'
import { startAgentBridge } from './agent/bridge'

/** The right end of the top bar: the last error, dismissible by clicking it. */
function TopBarStatus() {
  const error = useStore((s) => s.error)
  const clearError = useStore((s) => s.clearError)
  return error ? <span className="err" title={`${error} (click to dismiss)`} onClick={clearError}>{error}</span> : null
}

function PythonIcon() {
  return <svg width="20" height="20" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><path d="M12 2c-5 0-5 2-5 5v2h6v1H5c-4 0-4 8 0 8h1v-3c0-3 2-4 5-4h4c2 0 3-1 3-3V5c0-2-3-3-6-3Zm-3 2a1 1 0 1 1 0 2 1 1 0 0 1 0-2Z"/><path opacity=".65" d="M12 22c5 0 5-2 5-5v-2h-6v-1h8c4 0 4-8 0-8h-1v3c0 3-2 4-5 4H9c-2 0-3 1-3 3v3c0 2 3 3 6 3Zm3-2a1 1 0 1 1 0-2 1 1 0 0 1 0 2Z"/></svg>
}

function AgentIcon() {
  return (
    <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d="M12 3v3M12 18v3M4.2 7.5l2.6 1.5M17.2 15l2.6 1.5M4.2 16.5l2.6-1.5M17.2 9l2.6-1.5" />
      <rect x="7" y="7" width="10" height="10" rx="2.5" />
      <circle cx="10.2" cy="11.2" r="0.9" fill="currentColor" stroke="none" />
      <circle cx="13.8" cy="11.2" r="0.9" fill="currentColor" stroke="none" />
      <path d="M10 14.2c.6.6 1.2.9 2 .9s1.4-.3 2-.9" />
    </svg>
  )
}

function WorkspaceIcon() {
  return <svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M15 4v16m3-10-2 2 2 2"/></svg>
}

/** Shared model identity: the document name stays visible while the viewport changes. */
function ModelContext() {
  const tree = useStore((s) => s.tree)
  const association = useModelAssociation((s) => s.path)
  const status = useModelAssociation((s) => s.status)
  const zh = useLocale((s) => s.locale) === 'zh'
  if (!tree) return null
  const name = tree.fileName || (zh ? '未命名模型' : 'Untitled model')
  const state = status === 'missing'
    ? { label: zh ? '工作区文件已删除' : 'Workspace file deleted', cls: 'status-error' }
    : tree.dirty
      ? { label: zh ? '有未保存更改' : 'Unsaved changes', cls: 'status-warning' }
      : association
        ? { label: zh ? '来自工作区' : 'From workspace', cls: 'status-success' }
        : { label: zh ? '未关联工作区' : 'Not linked to workspace', cls: '' }
  return (
    <div className="model-context" title={`${name} · ${state.label}`}>
      <span className="model-context-name">{name}</span>
      <span className={`model-context-state ${state.cls}`}><span aria-hidden="true">●</span> {state.label}</span>
    </div>
  )
}

// The Geom Browser docks left and the geom editors right. Group Modifications floats like the desktop's.
const isDocked = (w: MWindow) =>
  w.role === 'browser' ||
  (w.role === 'geom' && w.screen !== 'Group Modifications') ||
  (w.role === 'screen' && w.screen === 'Vehicle')

export default function App() {
  useLocale((s) => s.locale)
  const loadTree = useStore((s) => s.loadTree)
  const handleEvent = useStore((s) => s.handleEvent)
  const setConnected = useStore((s) => s.setConnected)
  const run = useStore((s) => s.run)
  const tree = useStore((s) => s.tree)
  const windows = useMirror((s) => s.windows)
  const connected = useStore((s) => s.connected)
  const mirrorEnabled = useMirror((s) => s.enabled)
  const pythonBusy = useConsole((s) => s.busy)
  const workspaceOpen = useWorkspaceFiles((s) => s.open)
  const zh = useLocale((s) => s.locale) === 'zh'
  const mainRef = useRef<HTMLDivElement>(null)
  const panelHeight = usePanelHeight(mainRef)
  const [fullscreen, setFullscreen] = useState(false)
  const [leftPanelOpen, setLeftPanelOpen] = useState(true)
  useBlenderKeys()
  useLocaleLang()

  useEffect(() => {
    void run(async () => {
      await loadTree()
      useStore.getState().refitAll()
    })
    startAutosave()
    const conn = connectEvents(
      (msg) => {
        const m = useMirror.getState()
        if (msg.type === 'mirror_snapshot') m.snapshot(msg as unknown as { enabled: boolean; windows: MWindow[]; widgets: MWidget[]; dialogs: MDialog[] })
        else if (msg.type === 'mirror') m.apply((msg as unknown as { msgs: MirrorMsg[] }).msgs)
        else if (msg.type === 'dialog_done') m.dialogDone((msg as unknown as { seq: number }).seq)
        else handleEvent(msg as ServerEvent)
      },
      (c) => {
        setConnected(c)
        if (c) void run(loadTree)
      },
    )
    useMirror.getState().setSender((event) => conn.send({ type: 'mirror_event', event }))
    return conn.close
  }, [loadTree, handleEvent, setConnected, run])

  useEffect(() => {
    const file = tree?.fileName?.split(/[\\/]/).pop()
    document.title = file ? `${file} — WebVSP` : 'WebVSP'
  }, [tree?.fileName])

  // The page is the agent's compute host: it serves API calls while it is open.
  useEffect(() => {
    if (!connected) return
    const stop = startAgentBridge({
      onStatus: (up) => useAgent.getState().setHostConnected(up),
    })
    return stop
  }, [connected])

  const agentOpen = useAgent((s) => s.open)
  const all = Object.values(windows).sort((a, b) => a.id - b.id)
  const browserWin = all.find((w) => w.role === 'browser' && !w.closing) ?? all.find((w) => w.role === 'browser')
  const editorWin = all.find((w) => isDocked(w) && w.role !== 'browser' && !w.closing)
  const floating = all.filter((w) => w.role !== 'main' && !isDocked(w))
  const mainWin = all.find((w) => w.role === 'main')

  return (
    <div className="app">
      <div className="topbar" data-ready={connected ? '1' : '0'}>
        <MirrorMenuBar />
        <ModelContext />
        <span className="topbar-spacer" aria-hidden="true" />
        <button className="chrome-button" onClick={() => useAgent.getState().toggle()} data-testid="agent-open" title={zh ? '设计 Agent' : 'Design agent'} aria-label={zh ? '设计 Agent' : 'Design agent'} aria-pressed={agentOpen}>
          <AgentIcon />
        </button>
        <button className="chrome-button" onClick={() => useConsole.getState().openConsole()} data-testid="console-open" title={t('console.open')} aria-label={t('console.open')}>
          <PythonIcon />
        </button>
        <button className="chrome-button" onClick={() => useWorkspaceFiles.getState().toggle()} title={t('workspace.title')} aria-label={t('workspace.open')} aria-pressed={workspaceOpen} data-testid="workspace-open">
          <WorkspaceIcon />
        </button>
        <LanguageSwitch />
        <WasmToolbar />
        {!mirrorEnabled && connected && <span className="hint">{t('app.mirrorUnavailable')}</span>}
        <TopBarStatus />
      </div>
      <div className="main" ref={mainRef}>
        <SidePanel
          side="left"
          win={browserWin}
          open={!fullscreen && leftPanelOpen}
          height={panelHeight}
          showToggle={!fullscreen}
          onToggle={() => setLeftPanelOpen((open) => !open)}
        />
        <div className="viewer">
          <Viewport />
        </div>
        <SidePanel
          side="right"
          win={editorWin}
          open={!fullscreen}
          height={panelHeight}
          tabs={[{ id: 'inspector', label: zh ? '工程检查器' : 'Inspector', render: () => <EngineeringInspector /> }]}
        />
        <WorkspacePanel />
        {floating.map((w, i) => <FloatingWindow key={w.id} win={w} index={i} origin={mainWin} />)}
        <ResultsViewer />
        <AgentWorkbench />
        <PythonConsole />
      </div>
      <footer className="statusbar" aria-label={zh ? '状态栏' : 'Status bar'}>
        <div id="status-view-tools" />
        <ViewerOverlay fullscreen={fullscreen} onToggle={() => setFullscreen(!fullscreen)} />
        <span className="status-ready" role="status">{pythonBusy ? (zh ? '● Python 运行中' : '● Python running') : connected ? (zh ? '● 就绪' : '● Ready') : (zh ? '○ 加载中' : '○ Loading')}</span>
      </footer>
      <DialogHost />
      <DeleteConfirm />
    </div>
  )
}
