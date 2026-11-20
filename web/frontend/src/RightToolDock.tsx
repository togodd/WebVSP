import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react'
import { AgentWorkbench } from './agent/workbench/Workbench'
import { EngineeringInspector } from './agent/EngineeringInspector'
import { PythonConsole } from './console/PythonConsole'
import { useConsole } from './console/consoleStore'
import { useLocale } from './i18n'
import { DockedWindow } from './mirror/Dock'
import { GeomBrowserFooter } from './mirror/GeomBrowserFooter'
import { MirrorWindow } from './mirror/Window'
import type { MWindow } from './mirror/types'
import { WorkspacePanel } from './workspace/WorkspacePanel'
import './rightToolDock.css'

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
const readableScale = (win: MWindow, width: number, height: number) =>
  Math.min(1, width / nativeSize(win).w, height / nativeSize(win).h)
const READABLE_FLOOR = 0.9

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

function useElementSize(ref: React.RefObject<HTMLDivElement | null>) {
  const [box, setBox] = useState({ width: 0, height: 0 })
  useEffect(() => {
    const element = ref.current
    if (!element) return
    const measure = () => setBox({ width: element.clientWidth, height: element.clientHeight })
    const observer = new ResizeObserver(measure)
    observer.observe(element)
    measure()
    return () => observer.disconnect()
  }, [])
  return box
}

function GeometryDock({ browser, editor, zh, wideOpen, onWide }: { browser?: MWindow; editor?: MWindow; zh: boolean; wideOpen: boolean; onWide: (win: MWindow) => void }) {
  const panel = useRef<HTMLDivElement>(null)
  const size = useElementSize(panel)
  const [split, setSplit] = useState(44)
  const dragging = useRef(false)
  const headerHeight = 24
  const footerHeight = 34
  const separatorHeight = 7
  const treeHeight = editor ? Math.round(size.height * split / 100) : size.height
  const editorHeight = Math.max(0, size.height - treeHeight - separatorHeight)
  const label = zh ? { tree: '模型结构', props: '部件参数', waiting: '正在等待几何体浏览器…',
    hint: '从模型树或视口选择部件，查看对应参数。', resize: '调整几何树高度' }
    : { tree: 'Model tree', props: 'Component properties', waiting: 'Waiting for geometry browser…',
    hint: 'Select a component in the tree or viewport to see its properties.', resize: 'Resize model tree' }
  if (wideOpen) return <div className="right-geometry" ref={panel} />
  const editorScale = editor && editorHeight > headerHeight
    ? readableScale(editor, size.width, editorHeight - headerHeight) : 1
  const tooSmall = editorScale < READABLE_FLOOR
  return <div className="right-geometry" ref={panel}>
    <section className="right-geometry-tree" style={{ height: treeHeight }}>
      <h3>{label.tree}</h3>
      <div className="right-geometry-native" id="dock-right">
        {browser && size.width > 0 && treeHeight > headerHeight + footerHeight
          ? <DockedWindow win={browser} width={size.width}
                          height={treeHeight - headerHeight - footerHeight} />
          : <p className="right-dock-empty">{label.waiting}</p>}
      </div>
      {browser && treeHeight > headerHeight + footerHeight && <GeomBrowserFooter win={browser.id} />}
    </section>
    {editor ? <>
      <div className="right-geometry-separator" role="separator" tabIndex={0} aria-orientation="horizontal" aria-label={label.resize} aria-valuemin={25} aria-valuemax={75} aria-valuenow={split}
        onPointerDown={event => { if (event.button === 0) { dragging.current = true; event.currentTarget.setPointerCapture(event.pointerId) } }}
        onPointerMove={event => { const box = panel.current?.getBoundingClientRect(); if (dragging.current && box?.height) setSplit(clamp(Math.round((event.clientY - box.top) * 100 / box.height), 25, 75)) }}
        onLostPointerCapture={() => { dragging.current = false }}
        onDoubleClick={() => setSplit(44)}
        onKeyDown={event => { if (event.key === 'ArrowUp' || event.key === 'ArrowDown') { event.preventDefault(); setSplit(value => clamp(value + (event.key === 'ArrowDown' ? 4 : -4), 25, 75)) } }} />
      <section className="right-geometry-editor" style={{ height: editorHeight }}>
        <h3>{label.props}</h3>
        <div className="right-geometry-native">
          {tooSmall ? (
            <div className="right-readable" data-testid="readability-notice">
              <b>{zh ? `当前缩放 ${Math.round(editorScale * 100)}%，低于可读阈值` : `Scale ${Math.round(editorScale * 100)}% is below the readable floor`}</b>
              <p>{zh ? '参数表单不再缩小显示。全宽编辑按 100% 打开，可滚动查看完整表单。' : 'The form is no longer scaled down. Open it at 100% and scroll.'}</p>
              <button type="button" className="right-readable-action" data-testid="readability-open" onClick={() => onWide(editor)}>
                {zh ? '全宽编辑' : 'Edit at 100%'}
              </button>
            </div>
          ) : size.width > 0 && editorHeight > headerHeight
            ? <DockedWindow key={editor.id} win={editor} width={size.width} height={editorHeight - headerHeight} />
            : null}
        </div>
      </section>
    </> : <p className="right-geometry-hint">{label.hint}</p>}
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
  const [wide, setWide] = useState<MWindow | null>(null)
  const host = useRef<HTMLDivElement>(null)
  const buttons = useRef<(HTMLButtonElement | null)[]>([])
  const drag = useRef<{ x: number; width: number } | null>(null)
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
  function openWide(win: MWindow) { setWide(win) }
  function closeWide() { setWide(null) }
  useEffect(() => {
    if (!wide) return
    const onKey = (event: globalThis.KeyboardEvent) => { if (event.key === 'Escape') { event.preventDefault(); closeWide() } }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [wide])
  // Leaving the geometry tool, collapsing the dock or losing the editor closes the overlay.
  useEffect(() => { setWide(null) }, [dock.tool, dock.open])
  useEffect(() => { if (!editor) setWide(null) }, [editor])
  function collapse() {
    update({ ...dock, open: false })
    buttons.current[activeIndex]?.focus()
  }
  function resize(value: number) { update({ ...dock, width: clamp(value, 300, widthLimit) }) }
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
    const measure = () => setWidthLimit(Math.min(760, Math.max(300, Math.floor(main.clientWidth * 0.56))))
    observe.current = new ResizeObserver(measure)
    observe.current.observe(main)
    measure()
  }
  const contents: Record<Tool, ReactNode> = {
    geometry: visible && dock.tool === 'geometry' ? <GeometryDock browser={browser} editor={editor} zh={zh} wideOpen={!!wide} onWide={openWide} /> : null,
    workspace: <WorkspacePanel docked active={visible && dock.tool === 'workspace'} />,
    python: <PythonConsole docked active={visible && dock.tool === 'python'} />,
    agent: <AgentWorkbench docked onApprovalCount={setApprovalCount} />,
    inspector: visible && dock.tool === 'inspector' ? <EngineeringInspector /> : null,
  }
  return <div ref={setHost} className={`right-tool-dock${visible ? ' is-open' : ''}${dragging ? ' is-resizing' : ''}`} data-testid="right-tool-dock" hidden={fullscreen}>
    <div className="right-dock-content" style={{ width }} hidden={!visible} inert={!visible}>
      <div className="right-dock-handle" role="separator" tabIndex={0} aria-orientation="vertical" aria-label={zh ? '调整右侧工具坞宽度' : 'Resize right dock'} aria-valuemin={300} aria-valuemax={widthLimit} aria-valuenow={width}
        title={zh ? '拖动调整宽度 · 双击恢复默认' : 'Drag to resize · Double-click to reset'}
        onPointerDown={event => { if (event.button === 0) { event.preventDefault(); drag.current = { x: event.clientX, width }; setDragging(true); event.currentTarget.setPointerCapture(event.pointerId) } }}
        onPointerMove={event => { if (drag.current) resize(drag.current.width + drag.current.x - event.clientX) }}
        onLostPointerCapture={() => { drag.current = null; setDragging(false) }}
        onDoubleClick={() => update({ ...dock, width: DEFAULT_WIDTH })}
        onKeyDown={event => { if (event.key === 'ArrowLeft' || event.key === 'ArrowRight') { event.preventDefault(); resize(width + (event.key === 'ArrowLeft' ? 20 : -20)) } }} />
      <header className="right-dock-header"><h2>{label(current)}</h2>
        {dock.tool === 'geometry' && editor && <button type="button" className="right-dock-mode" data-testid="dock-wide" onClick={() => openWide(editor)}>{zh ? '全宽编辑' : '100%'}</button>}
        <button type="button" className="right-dock-collapse" data-testid="dock-widen"
          onClick={() => update({ ...dock, width: width >= widthLimit - 1 ? DEFAULT_WIDTH : widthLimit })}
          aria-label={zh ? (width >= widthLimit - 1 ? '恢复默认宽度' : '加宽工具坞') : (width >= widthLimit - 1 ? 'Restore width' : 'Widen dock')}
          title={zh ? (width >= widthLimit - 1 ? '恢复默认宽度' : '加宽工具坞') : (width >= widthLimit - 1 ? 'Restore width' : 'Widen dock')}>
          {width >= widthLimit - 1 ? '⇥' : '⇤'}
        </button>
        <button type="button" className="right-dock-collapse" onClick={collapse} aria-label={zh ? '收起右侧工具坞' : 'Collapse right dock'} title={zh ? '收起右侧工具坞' : 'Collapse right dock'} data-testid="dock-collapse">›</button>
      </header>
      {wide && <div className="right-wide" role="dialog" aria-modal="true" aria-label={zh ? '全宽编辑' : 'Edit at 100%'} data-testid="wide-editor">
        <header className="right-wide-head">
          <b>{zh ? '全宽编辑' : 'Edit at 100%'}</b>
          <span className="right-wide-scale">100%</span>
          <span className="right-wide-name">{wide.screen || wide.title || ''}</span>
          <button type="button" className="right-dock-mode" onClick={closeWide} data-testid="wide-exit">{zh ? '退出  Esc' : 'Exit  Esc'}</button>
        </header>
        <div className="right-wide-body">
          {browser && <section className="right-wide-tree" aria-label={zh ? '模型结构' : 'Model tree'}><MirrorWindow win={browser} scale={1} /></section>}
          <section className="right-wide-form" aria-label={zh ? '部件参数' : 'Component properties'}><MirrorWindow win={wide} scale={1} /></section>
        </div>
      </div>}
      {tools.map(tool => <section key={tool.id} className="right-dock-panel" role="tabpanel" id={`right-pane-${tool.id}`} aria-labelledby={`right-tool-${tool.id}`} hidden={!visible || dock.tool !== tool.id} inert={!visible || dock.tool !== tool.id}>
        {visited.has(tool.id) ? contents[tool.id] : null}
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
          <span>{label(tool)}</span>{status && <i className="right-tool-indicator" aria-hidden="true" />}
        </button>
      })}
    </div>
  </div>
}
