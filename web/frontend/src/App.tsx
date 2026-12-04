import { lazy, Suspense, useEffect, useState } from 'react'
import { connectEvents } from './api/client'
import { startAutosave } from './api/autosave'
import type { ServerEvent } from './api/types'
import { useBlenderKeys } from './mirror/blenderKeys'
import { DeleteConfirm } from './mirror/DeleteConfirm'
import { DialogHost } from './mirror/Dialogs'
import { useMirror } from './mirror/store'
import type { MDialog, MirrorMsg, MWidget, MWindow } from './mirror/types'
import { ViewerOverlay } from './mirror/ViewerOverlay'
import { FloatingWindow, MirrorMenuBar } from './mirror/Window'
import { t, useLocale, useLocaleLang } from './i18n'
import { LanguageSwitch } from './i18n/LanguageSwitch'
import { useStore } from './store'
import { Viewport } from './viewport/Viewport'
import { viewportEnabled } from './viewport/renderPolicy'
import { useViewer } from './viewer/store'
import { useModelAssociation } from './workspace/modelAssociation'
import { useConsole } from './console/consoleStore'
import { WasmToolbar } from './WasmToolbar'
import { startAgentBridge } from './agent/bridge'
import { RightToolDock } from './RightToolDock'

const ResultsViewer = lazy(() => import('./viewer/ResultsViewer').then(module => ({ default: module.ResultsViewer })))

function DeferredResultsViewer() {
  const open = useViewer(state => state.open)
  const [visited, setVisited] = useState(false)
  if (open && !visited) setVisited(true)
  return (open || visited) && <Suspense fallback={null}><ResultsViewer /></Suspense>
}

/** The right end of the top bar: the last error, dismissible by clicking it. */
function TopBarStatus() {
  const error = useStore((s) => s.error)
  const clearError = useStore((s) => s.clearError)
  return error ? <span className="err" title={`${error} (click to dismiss)`} onClick={clearError}>{error}</span> : null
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

// The Geom Browser and geom editors share the right dock. Group Modifications floats like the desktop's.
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
  const zh = useLocale((s) => s.locale) === 'zh'
  const [fullscreen, setFullscreen] = useState(false)
  const showViewport = viewportEnabled(window.location.search)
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
    document.title = file ? `${file} — 智能飞行器概念设计平台` : '智能飞行器概念设计平台'
  }, [tree?.fileName])

  // The page is the agent's compute host: it serves API calls while it is open.
  useEffect(() => {
    if (!connected) return
    return startAgentBridge()
  }, [connected])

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
        <LanguageSwitch />
        <WasmToolbar />
        {!mirrorEnabled && connected && <span className="hint">{t('app.mirrorUnavailable')}</span>}
        <TopBarStatus />
      </div>
      <div className="main">
        <div className="viewer">
          {showViewport && <Viewport />}
          <DeferredResultsViewer />
        </div>
        <RightToolDock browser={browserWin} editor={editorWin} fullscreen={fullscreen} />
        {floating.map((w, i) => <FloatingWindow key={w.id} win={w} index={i} origin={mainWin} />)}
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
