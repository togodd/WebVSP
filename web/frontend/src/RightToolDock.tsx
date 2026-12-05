import { lazy, Suspense, useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { useAgentLauncher } from './agent/workbench/launcher'
import { useConsole } from './console/consoleStore'
import { useLocale } from './i18n'
import { GeomBrowserFooter } from './mirror/GeomBrowserFooter'
import { MirrorWindow } from './mirror/Window'
import type { MWindow } from './mirror/types'
import { sendMirror } from './mirror/store'
import { WorkspacePanel } from './workspace/WorkspacePanel'
import './rightToolDock.css'

const PythonConsole = lazy(() => import('./console/PythonConsole').then(module => ({ default: module.PythonConsole })))
const AgentWorkbench = lazy(() => import('./agent/workbench/Workbench').then(module => ({ default: module.AgentWorkbench })))
const EngineeringInspector = lazy(() => import('./agent/EngineeringInspector').then(module => ({ default: module.EngineeringInspector })))

const tools = [
  { id: 'geometry', zh: '几何', en: 'Geometry', test: 'geometry-open', icon: 'm10 2 7 4v8l-7 4-7-4V6l7-4Zm-7 4 7 4 7-4m-7 4v8M6.5 4 7 4.3' },
  { id: 'workspace', zh: '工作区', en: 'Workspace', test: 'workspace-open', icon: 'M2 6a2 2 0 0 1 2-2h4l2 2h6a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2Z' },
  { id: 'python', zh: 'Python', en: 'Python', test: 'console-open', icon: 'm6 6-4 4 4 4m8-8 4 4-4 4m-3-10-2 12' },
  { id: 'agent', zh: 'Agent', en: 'Agent', test: 'agent-open', icon: 'M10 2v3m-5 4H3m14 0h-2M6 5h8a2 2 0 0 1 2 2v7a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2Zm1.5 5h.1m4.8 0h.1M8 13h4' },
  { id: 'inspector', zh: '检查器', en: 'Inspector', test: 'side-tab-inspector', icon: 'M5 4h10v14H5zM8 2h4v4H8m0 6 1.5 1.5L13 10' },
] as const

type Tool = typeof tools[number]['id']
const KEY = 'webvsp.rightDock'
const DEFAULT_WIDTH = 460
const clamp = (value: number, min: number, max: number) => Math.max(min, Math.min(max, value))
const nativeSize = (win: MWindow) => ({ w: win.dw ?? win.w, h: win.dh ?? win.h })

function loadDock(): { tool: Tool; open: boolean; width: number } {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? 'null')
    if (saved && tools.some(item => item.id === saved.tool) && typeof saved.open === 'boolean' && Number.isFinite(saved.width)) {
      return { ...saved, width: clamp(saved.width, 300, 760) }
    }
    if (localStorage.getItem('webvsp.agent.drawer') === '1') return { tool: 'agent', open: true, width: DEFAULT_WIDTH }
  } catch { /* Use defaults if storage is unavailable. */ }
  return { tool: 'geometry', open: true, width: DEFAULT_WIDTH }
}

type GeometryMode = 'both' | 'structure' | 'properties'
const GEOMETRY_MODE_KEY = 'webvsp.geometry.mode'
/** Keep the real FLTK layout and event coordinates; give resizable windows the dock's width. */
function GeometryMirror({ win, tree = false }: { win: MWindow; tree?: boolean }) {
  const region = useRef<HTMLDivElement>(null)
  const { w: nativeWidth, h: nativeHeight } = nativeSize(win)
  const { id, w, h, rs, closing } = win
  useEffect(() => {
    const el = region.current
    if (!el || closing || (!tree && !rs)) return
    let timer: ReturnType<typeof setTimeout>
    const observer = new ResizeObserver(([entry]) => {
      clearTimeout(timer)
      const width = Math.max(nativeWidth, Math.floor(entry.contentRect.width))
      const titleBand = parseFloat(getComputedStyle(el).getPropertyValue('--geom-title-band'))
      // Only the tree's flexible body shrinks. Keep the properties' vertical layout intact.
      const height = tree ? Math.max(200, Math.floor(entry.contentRect.height + titleBand)) : nativeHeight
      if (width !== w || height !== h) timer = setTimeout(() => sendMirror({ op: 'resize', win: id, w: width, h: height }), 60)
    })
    observer.observe(el)
    return () => { observer.disconnect(); clearTimeout(timer) }
  }, [id, w, h, rs, closing, nativeWidth, nativeHeight, tree])

  return <div ref={region} className="right-geometry-mirror" data-tree={tree || undefined}>
    <MirrorWindow win={win} />
  </div>
}

function loadGeometryMode(): GeometryMode {
  try {
    const saved = localStorage.getItem(GEOMETRY_MODE_KEY)
    if (saved === 'both' || saved === 'structure' || saved === 'properties') return saved
  } catch { /* Storage is optional. */ }
  return 'both'
}

/** The tree is compact and the properties take the rest; neither is scaled down. */
function GeometryDock({ browser, editor, zh }: { browser?: MWindow; editor?: MWindow; zh: boolean }) {
  const [mode, setMode] = useState<GeometryMode>(loadGeometryMode)
  const label = zh ? { tree: '模型结构', props: '部件参数', waiting: '正在等待几何体浏览器…',
    hint: '从模型树或视口选择部件，查看对应参数。', both: '结构与参数', structure: '仅结构', properties: '仅参数' }
    : { tree: 'Model tree', props: 'Component properties', waiting: 'Waiting for geometry browser…',
    hint: 'Select a component in the tree or viewport to see its properties.', both: 'Tree and properties', structure: 'Tree only', properties: 'Properties only' }
  function choose(next: GeometryMode) {
    setMode(next)
    try { localStorage.setItem(GEOMETRY_MODE_KEY, next) } catch { /* Storage is optional. */ }
  }
  const showTree = mode !== 'properties'
  const showProperties = mode !== 'structure' && !!editor
  const tree = <section className="right-geometry-tree" data-compact={showProperties || undefined}>
    <h3>{label.tree}</h3>
    <div className="right-geometry-native" id="dock-right" role="region" aria-label={label.tree} tabIndex={0}>
      {browser
        ? <GeometryMirror win={browser} tree />
        : <p className="right-dock-empty">{label.waiting}</p>}
    </div>
    {browser && <GeomBrowserFooter win={browser.id} />}
  </section>
  return <div className="right-geometry">
    <div className="right-geometry-modes" role="group" aria-label={zh ? '几何视图' : 'Geometry view'}>
      {(['both', 'structure', 'properties'] as const).map(item =>
        <button key={item} type="button" className={mode === item ? 'is-active' : ''} aria-pressed={mode === item}
                data-testid={`geometry-mode-${item}`} onClick={() => choose(item)}>{label[item]}</button>)}
    </div>
    <div className={`right-geometry-body mode-${mode}`}>
      {showTree && tree}
      {showProperties && <section className="right-geometry-editor" aria-label={label.props}>
        <h3>{label.props}</h3>
        <div className="right-geometry-native" role="region" aria-label={label.props} tabIndex={0}>
          <GeometryMirror key={editor.id} win={editor} />
        </div>
      </section>}
      {!showProperties && !showTree && <p className="right-geometry-hint">{label.hint}</p>}
    </div>
  </div>
}

export function RightToolDock({ browser, editor, fullscreen }: { browser?: MWindow; editor?: MWindow; fullscreen: boolean }) {
  const zh = useLocale(state => state.locale) === 'zh'
  const pythonBusy = useConsole(state => state.busy)
  const [dock, setDock] = useState(loadDock)
  const [visited, setVisited] = useState(() => new Set<Tool>(dock.open ? [dock.tool] : []))
  const [approvalCount, setApprovalCount] = useState(0)
  const [widthLimit, setWidthLimit] = useState(760)
  const [dragging, setDragging] = useState(false)
  const launch = useAgentLauncher(state => state.pending)
  const incomingScript = useConsole(state => state.incomingScript)
  const host = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!launch) return
    setVisited(old => new Set([...old, 'agent']))
    setDock(current => {
      if (current.tool === 'agent' && current.open) return current
      const next = { ...current, tool: 'agent' as Tool, open: true }
      try { localStorage.setItem(KEY, JSON.stringify(next)) } catch { /* Storage is optional. */ }
      return next
    })
  }, [launch])
  useEffect(() => {
    const onFocusGeom = () => {
      setVisited(old => new Set([...old, 'geometry']))
      setDock(current => {
        if (current.tool === 'geometry' && current.open) return current
        const next = { ...current, tool: 'geometry' as const, open: true }
        try { localStorage.setItem(KEY, JSON.stringify(next)) } catch { /* Storage is optional. */ }
        return next
      })
    }
    window.addEventListener('webvsp:focus-geom-editor', onFocusGeom)
    return () => window.removeEventListener('webvsp:focus-geom-editor', onFocusGeom)
  }, [])
  useEffect(() => {
    if (incomingScript === null) return
    setVisited(old => new Set([...old, 'python']))
    setDock(current => {
      if (current.tool === 'python' && current.open) return current
      const next = { ...current, tool: 'python' as const, open: true }
      try { localStorage.setItem(KEY, JSON.stringify(next)) } catch { /* Storage is optional. */ }
      return next
    })
  }, [incomingScript])
  const buttons = useRef<(HTMLButtonElement | null)[]>([])
  const drag = useRef<{ x: number; width: number } | null>(null)
  const restoreWidth = useRef<number | null>(null)
  const activeIndex = tools.findIndex(tool => tool.id === dock.tool)
  const current = tools[activeIndex]
  const visible = dock.open && !fullscreen
  const width = Math.min(dock.width, widthLimit)
  const label = (item: typeof tools[number]) => zh ? item.zh : item.en

  function update(next: typeof dock) {
    setDock(next)
    try { localStorage.setItem(KEY, JSON.stringify(next)) } catch { /* Storage is optional. */ }
  }
  function choose(tool: Tool) {
    setVisited(old => new Set([...old, tool]))
    update({ ...dock, tool, open: true })
  }
  function collapse() {
    update({ ...dock, open: false })
    buttons.current[activeIndex]?.focus()
  }
  function resize(value: number) { update({ ...dock, width: clamp(value, Math.min(300, widthLimit), widthLimit) }) }
  function toggleWidth() {
    if (width >= widthLimit - 1) {
      update({ ...dock, width: restoreWidth.current ?? Math.min(DEFAULT_WIDTH, Math.max(300, widthLimit - 80)) })
      restoreWidth.current = null
    } else {
      restoreWidth.current = width
      update({ ...dock, width: widthLimit })
    }
  }
  function onRailKey(event: KeyboardEvent, index: number) {
    const delta = event.key === 'ArrowDown' ? 1 : event.key === 'ArrowUp' ? -1 : 0
    const target = event.key === 'Home' ? 0 : event.key === 'End' ? tools.length - 1 : delta ? (index + delta + tools.length) % tools.length : -1
    if (target < 0) return
    event.preventDefault()
    buttons.current[target]?.focus()
  }
  // Observe the parent, not the panel itself; CSS handles the narrow-screen drawer.
  const observe = useRef<ResizeObserver | null>(null)
  function setHost(element: HTMLDivElement | null) {
    if (host.current === element) return
    observe.current?.disconnect()
    host.current = element
    const main = element?.parentElement
    if (!main) return
    const measure = () => {
      const rail = parseFloat(getComputedStyle(element).getPropertyValue('--tool-rail-width'))
      const available = main.clientWidth <= 850 ? main.clientWidth - rail : main.clientWidth * 0.56
      setWidthLimit(Math.min(760, Math.max(1, Math.floor(available))))
    }
    observe.current = new ResizeObserver(measure)
    observe.current.observe(main)
    measure()
  }
  const contents: Record<Tool, ReactNode> = {
    geometry: visible && dock.tool === 'geometry' ? <GeometryDock browser={browser} editor={editor} zh={zh} /> : null,
    workspace: <WorkspacePanel docked active={visible && dock.tool === 'workspace'} />,
    python: <PythonConsole docked active={visible && dock.tool === 'python'} />,
    agent: <AgentWorkbench docked onApprovalCount={setApprovalCount} onWorkspace={() => choose('workspace')} />,
    inspector: visible && dock.tool === 'inspector' ? <EngineeringInspector /> : null,
  }
  return <div ref={setHost} className={`right-tool-dock${visible ? ' is-open' : ''}${dragging ? ' is-resizing' : ''}`} data-testid="right-tool-dock" hidden={fullscreen}>
    <div className="right-dock-content" style={{ width }} hidden={!visible} inert={!visible}>
      <div className="right-dock-handle" role="separator" tabIndex={0} aria-orientation="vertical" aria-label={zh ? '调整右侧工具坞宽度' : 'Resize right dock'} aria-valuemin={Math.min(300, widthLimit)} aria-valuemax={widthLimit} aria-valuenow={width}
        title={zh ? '拖动调整宽度 · 双击恢复默认' : 'Drag to resize · Double-click to reset'}
        onPointerDown={event => { if (event.button === 0) { event.preventDefault(); drag.current = { x: event.clientX, width }; setDragging(true); event.currentTarget.setPointerCapture(event.pointerId) } }}
        onPointerMove={event => { if (drag.current) resize(drag.current.width + drag.current.x - event.clientX) }}
        onLostPointerCapture={() => { drag.current = null; setDragging(false) }}
        onDoubleClick={() => update({ ...dock, width: DEFAULT_WIDTH })}
        onKeyDown={event => { if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') { event.preventDefault(); resize(width + (event.key === 'ArrowLeft' ? 20 : -20)) } }} />
      <header className="right-dock-header">
        <h2>{label(current)}</h2>
        <div className="right-dock-actions">
          <button type="button" className="right-dock-icon" data-testid="dock-widen"
            disabled={widthLimit <= 300}
            onClick={toggleWidth}
            aria-label={zh ? (width >= widthLimit - 1 ? '恢复宽度' : '加宽工具坞') : (width >= widthLimit - 1 ? 'Restore width' : 'Widen dock')}
            title={zh ? (width >= widthLimit - 1 ? '恢复宽度' : '加宽工具坞') : (width >= widthLimit - 1 ? 'Restore width' : 'Widen dock')}>
            <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d={width >= widthLimit - 1 ? 'M16 5v10M4 10h9m-4-4 4 4-4 4' : 'M4 5v10m12-5H7m4-4-4 4 4 4'} />
            </svg>
          </button>
          <button type="button" className="right-dock-icon" onClick={collapse} aria-label={zh ? '收起右侧工具坞' : 'Collapse right dock'} title={zh ? '收起右侧工具坞' : 'Collapse right dock'} data-testid="dock-collapse">
            <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="m8 5 5 5-5 5" /></svg>
          </button>
        </div>
      </header>
      {tools.map(tool => <section key={tool.id} className="right-dock-panel" role="tabpanel" id={`right-pane-${tool.id}`} aria-labelledby={`right-tool-${tool.id}`} hidden={!visible || dock.tool !== tool.id} inert={!visible || dock.tool !== tool.id}>
        {visited.has(tool.id) && <Suspense fallback={<div className="dock-loading" role="status">
          {zh ? '加载中…' : 'Loading…'}
        </div>}>{contents[tool.id]}</Suspense>}
      </section>)}
    </div>
    <div className="right-dock-rail" role="tablist" aria-orientation="vertical" aria-label={zh ? '右侧工具' : 'Right tools'}>
      {tools.map((tool, index) => {
        const selected = visible && tool.id === dock.tool
        const status = tool.id === 'agent' && approvalCount > 0 ? (zh ? `${approvalCount} 项待审批` : `${approvalCount} pending approvals`) : tool.id === 'python' && pythonBusy ? (zh ? '运行中' : 'Running') : ''
        return <button type="button" role="tab" key={tool.id} id={`right-tool-${tool.id}`} ref={element => { buttons.current[index] = element }} data-testid={tool.test}
          tabIndex={index === activeIndex ? 0 : -1} aria-controls={`right-pane-${tool.id}`} aria-selected={selected} aria-label={[label(tool), status].filter(Boolean).join(' · ')} title={[label(tool), status].filter(Boolean).join(' · ')}
          onClick={() => selected ? collapse() : choose(tool.id)} onKeyDown={event => onRailKey(event, index)}>
          <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.45" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d={tool.icon} /></svg>
          {status && <i className="right-tool-indicator" aria-hidden="true" />}
        </button>
      })}
    </div>
  </div>
}
