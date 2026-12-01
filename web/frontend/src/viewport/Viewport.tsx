import { Canvas } from '@react-three/fiber'
import { useCallback,useEffect,useRef,useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from '../api/client'
import { useLocale } from '../i18n'
import { useStore,type Layout,type ViewName } from '../store'
import { useViewer } from '../viewer/store'
import { useViewKeys,ViewTools } from './camera'
import { CandidateBanner } from './CandidateBanner'
import { useGridPlace } from './GroundGrid'
import { KeysHelp } from './KeysHelp'
import { Scene } from './PaneCanvas'
import { gizmoInteraction,isToggleClick } from './paneContext'
import { TransformHud } from './transform'
import { SelectionHud } from './SelectionHud'
import { isSoftwareWebGL, visibleViewport } from './renderPolicy'

/** Each pane: its camera's view requests and projection. */
export interface Pane {
  request: { name: ViewName; n: number }
  /** The last view chosen for it (top, front, iso...): what it frames a new model from */
  view: ViewName
  ortho: boolean
  /** Orthographic only because an axis view switched it (it was perspective): turning away
   *  from the axis goes back to perspective, as Blender's auto perspective does. */
  autoOrtho: boolean
}

/** Views along an axis: they switch the pane to orthographic. */
export const AXIS_VIEWS: ViewName[] = ['top', 'bottom', 'front', 'rear', 'left', 'right']

/** Views that turn away from an axis: back to perspective if an axis view made it orthographic. */
export const OFF_AXIS_VIEWS: ViewName[] = ['leftiso', 'rightiso', 'orbit-left', 'orbit-right', 'orbit-up', 'orbit-down']

/** A pane given a view: its request, and Blender's auto perspective. */
export function withView(p: Pane, name: ViewName): Pane {
  const next: Pane = { ...p, request: { name, n: p.request.n + 1 }, view: isNamedView(name) ? name : p.view }
  if (AXIS_VIEWS.includes(name)) {
    if (!p.ortho) Object.assign(next, { ortho: true, autoOrtho: true })
  } else if (OFF_AXIS_VIEWS.includes(name) && p.autoOrtho) {
    Object.assign(next, { ortho: false, autoOrtho: false })
  }
  return next
}

/** Views that set a direction (not fits or relative orbits). */
export const isNamedView = (v: ViewName) => !['fit', 'center', 'orbit-left', 'orbit-right', 'orbit-up', 'orbit-down', 'flip'].includes(v)

/** Changing the layout: how long the panes take to fade out, and how long the new ones get to
 *  frame the model before fading in (ms). Keep LAYOUT_FADE_MS in step with the CSS. */
export const LAYOUT_FADE_MS = 160

export const LAYOUT_SETTLE_MS = 450

/** The panes of each layout and the views they open with. */
export const LAYOUT_VIEWS: Record<Layout, ViewName[]> = {
  one: ['leftiso'],
  twoH: ['leftiso', 'top'],
  twoV: ['leftiso', 'top'],
  four: ['top', 'leftiso', 'front', 'left'],
}

/**
 * The 3D view: one pane, or two or four (Window > One / Two Horizontal / Two Vertical / Four in
 * desktop OpenVSP), each with its own camera. The toolbar, view keys and the View menu act on
 * the active pane (outlined; click a pane to make it active).
 */
export function Viewport() {
  const zh = useLocale((s) => s.locale) === 'zh'
  const [toolsHost, setToolsHost] = useState<HTMLElement | null>(null)
  useEffect(() => { setToolsHost(document.getElementById('status-view-tools')) }, [])
  const layout = useStore((s) => s.layout)
  const setLayout = useStore((s) => s.setLayout)
  const storeOrtho = useStore((s) => s.ortho)
  const storeToggleOrtho = useStore((s) => s.toggleOrtho)
  const viewRequest = useStore((s) => s.viewRequest)
  const fitAll = useStore((s) => s.fitAll)
  const grid = useStore((s) => s.grid)
  const toggleGrid = useStore((s) => s.toggleGrid)
  const gridPlace = useGridPlace()
  const count = LAYOUT_VIEWS[layout].length
  const paneHosts = useRef<(HTMLDivElement | null)[]>([])
  const [renderable, setRenderable] = useState(true)
  const software = isSoftwareWebGL()

  // Splitting gives every pane its layout's view; going back to one view keeps the camera of
  // the pane that was active.
  const [panes, setPanes] = useState<Pane[]>(() =>
    LAYOUT_VIEWS[layout].map((name) => withView({ request: { name: 'fit', n: 0 }, view: name, ortho: storeOrtho, autoOrtho: false }, name)),
  )
  const [active, setActive] = useState(0)
  useEffect(() => {
    const update = () => setRenderable(paneHosts.current.slice(0, count).some(visibleViewport))
    update()
    document.addEventListener('visibilitychange', update)
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update)
    paneHosts.current.slice(0, count).forEach((element) => element && observer?.observe(element))
    return () => {
      document.removeEventListener('visibilitychange', update)
      observer?.disconnect()
    }
  }, [count, layout])
  const firstLayout = useRef(true)
  useEffect(() => {
    if (firstLayout.current) {
      firstLayout.current = false
      return
    }
    setPanes((prev) => {
      const n = Math.max(...prev.map((p) => p.request.n)) + 1
      if (layout === 'one') {
        const kept = prev[active] ?? prev[0]
        return [{ ...kept, request: { ...kept.request, n: kept.request.n } }]
      }
      return LAYOUT_VIEWS[layout].map((name, i) =>
        withView({ request: { name: 'fit', n: n + i - 1 }, view: name, ortho: prev[i]?.ortho ?? storeOrtho, autoOrtho: prev[i]?.autoOrtho ?? false }, name),
      )
    })
    setActive(0)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layout])

  const requestView = useCallback(
    (name: ViewName) =>
      setPanes((prev) => prev.map((p, i) => (i === active ? withView(p, name) : p))),
    [active],
  )
  // The View menu, and anything else asking the store for a view: the active pane.
  const lastStoreRequest = useRef(viewRequest.n)
  useEffect(() => {
    if (viewRequest.n === lastStoreRequest.current) return
    lastStoreRequest.current = viewRequest.n
    requestView(viewRequest.name)
  }, [viewRequest, requestView])
  // A model loaded or replaced: every pane frames it again from its own view (top, front,
  // iso...). Its view rather than 'fit' (keep the current direction): at startup a pane may not
  // have reached its view yet when the model arrives.
  const lastFitAll = useRef(fitAll)
  useEffect(() => {
    if (fitAll === lastFitAll.current) return
    lastFitAll.current = fitAll
    setPanes((prev) => prev.map((p) => withView(p, p.view)))
  }, [fitAll])
  const toggleOrtho = useCallback(() => {
    // Chosen by hand: no longer automatic.
    const ortho = !(panes[active] ?? panes[0]).ortho
    setPanes((prev) => prev.map((p, i) => (i === active ? { ...p, ortho, autoOrtho: false } : p)))
    // Remembered for the single view (the store keeps the last projection chosen by hand).
    if (layout === 'one' && ortho !== useStore.getState().ortho) storeToggleOrtho()
  }, [panes, active, layout, storeToggleOrtho])

  // Changing the layout: the panes fade out, the layout changes while they're hidden, the new
  // panes get a moment to frame the model, and they fade back in. The view takes no input
  // meanwhile (and another layout click waits).
  const [swapping, setSwapping] = useState(false)
  const swappingRef = useRef(false)
  const changeLayout = useCallback(
    (l: Layout) => {
      if (swappingRef.current || l === useStore.getState().layout) return
      swappingRef.current = true
      setSwapping(true)
      window.setTimeout(() => {
        setLayout(l)
        window.setTimeout(() => {
          swappingRef.current = false
          setSwapping(false)
        }, LAYOUT_SETTLE_MS)
      }, LAYOUT_FADE_MS)
    },
    [setLayout],
  )

  // The keys are the results viewer's while it's open (it covers this view).
  const keysActive = useCallback(
    () => !swappingRef.current && !document.querySelector('.modal-backdrop') && !useViewer.getState().open,
    [],
  )
  useViewKeys(requestView, toggleOrtho, keysActive)
  const down = useRef<[number, number] | null>(null)
  const current = panes[active] ?? panes[0]
  return (
    <div className="viewport">
      {/* The view toolbar, and the keyboard shortcuts button floating beside it. */}
      {toolsHost && createPortal(<div className="status-view-tools">
        <span className="status-pane">{zh ? '视口' : 'View'} {active + 1}</span>
        <ViewTools
          onView={requestView}
          ortho={current?.ortho ?? storeOrtho}
          onToggleOrtho={toggleOrtho}
          grid={grid}
          onToggleGrid={toggleGrid}
          layout={layout}
          onLayout={changeLayout}
          compact
          currentView={current?.view}
        />
        <KeysHelp />
      </div>, toolsHost)}
      <TransformHud />
      <SelectionHud />
      <CandidateBanner />
      <div className={`viewport-panes ${layout}` + (swapping ? ' swapping' : '')} aria-busy={swapping}>
        {panes.slice(0, count).map((pane, i) => (
          <div
            key={i}
            ref={(element) => { paneHosts.current[i] = element }}
            className={'viewport-pane' + (count > 1 && i === active ? ' active' : '')}
            onPointerDownCapture={() => setActive(i)}
          >
            {/* Resize on every frame while the side panels slide: the default (debounced) resize
                stretches the old frame for the whole animation and then snaps. */}
            <Canvas
              frameloop={renderable ? 'demand' : 'never'}
              dpr={software ? 1 : [1, 2]}
              resize={{ scroll: false, debounce: 0 }}
              onPointerDown={(e) => (down.current = [e.clientX, e.clientY])}
              onPointerMissed={(e) => {
                // A click on nothing deselects everything; an orbit or pan drag doesn't.
                const d = down.current
                if (performance.now() - gizmoInteraction.pressedAt < 1000) return
                if (e.button === 0 && !isToggleClick(e) && d && Math.hypot(e.clientX - d[0], e.clientY - d[1]) <= 4) void api.pick('')
              }}
            >
              <Scene
                ortho={pane.ortho}
                request={pane.request}
                gridPlace={gridPlace}
                active={i === active}
                // Turning a pane with the mouse leaves its axis view: back to perspective if
                // the axis view made it orthographic.
                onRotate={() =>
                  setPanes((prev) => prev.map((p, k) => (k === i && p.autoOrtho ? { ...p, ortho: false, autoOrtho: false } : p)))
                }
                // The orientation gizmo's balls: that axis view in this pane, as the keys give it.
                onAxisView={(view) => setPanes((prev) => prev.map((p, k) => (k === i ? withView(p, view) : p)))}
              />
            </Canvas>
          </div>
        ))}
      </div>
    </div>
  )
}
