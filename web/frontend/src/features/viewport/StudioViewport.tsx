import { Canvas } from '@react-three/fiber'
import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../api/client'
import type { StudioSnapshot } from '../../domain/projection/selectStudioState'
import { useLocale } from '../../i18n'
import { useLayoutStore, type ViewportBg } from '../../shell/layoutStore'
import { useStore, type Layout, type ViewName } from '../../store'
import { useViewer } from '../../viewer/store'
import { useViewKeys } from '../../viewport/camera'
import { useGridPlace } from '../../viewport/GroundGrid'
import { Scene } from '../../viewport/PaneCanvas'
import { gizmoInteraction, isToggleClick } from '../../viewport/paneContext'
import { isSoftwareWebGL, viewportEnabled, visibleViewport } from '../../viewport/renderPolicy'
import { TransformHud } from '../../viewport/transform'
import { CpFieldHud, CpFieldMesh } from './CpFieldOverlay'
import { FloatingActionPill } from './FloatingActionPill'
import './viewport.css'

interface Pane {
  request: { name: ViewName; n: number }
  view: ViewName
  ortho: boolean
  autoOrtho: boolean
}

const AXIS_VIEWS: ViewName[] = ['top', 'bottom', 'front', 'rear', 'left', 'right']
const OFF_AXIS_VIEWS: ViewName[] = ['leftiso', 'rightiso', 'orbit-left', 'orbit-right', 'orbit-up', 'orbit-down']
const isNamedView = (v: ViewName) =>
  !['fit', 'center', 'orbit-left', 'orbit-right', 'orbit-up', 'orbit-down', 'flip'].includes(v)

function withView(p: Pane, name: ViewName): Pane {
  const next: Pane = { ...p, request: { name, n: p.request.n + 1 }, view: isNamedView(name) ? name : p.view }
  if (AXIS_VIEWS.includes(name)) {
    if (!p.ortho) Object.assign(next, { ortho: true, autoOrtho: true })
  } else if (OFF_AXIS_VIEWS.includes(name) && p.autoOrtho) {
    Object.assign(next, { ortho: false, autoOrtho: false })
  }
  return next
}

const LAYOUT_VIEWS: Record<Layout, ViewName[]> = {
  one: ['leftiso'],
  twoH: ['leftiso', 'top'],
  twoV: ['leftiso', 'top'],
  four: ['top', 'leftiso', 'front', 'left'],
}

const BG_MAP: Record<ViewportBg, { hex: string; light: boolean; titleZh: string; titleEn: string }> = {
  dark: { hex: '#0b0e13', light: false, titleZh: '深空暗房画布', titleEn: 'Darkroom canvas' },
  studio: { hex: '#2a323d', light: false, titleZh: '中灰影棚画布', titleEn: 'Studio gray canvas' },
  paper: { hex: '#f5f7fa', light: true, titleZh: '浅色白纸画布（适合评审截图）', titleEn: 'Paper light canvas' },
}

export function StudioViewport({ snapshot }: { snapshot: StudioSnapshot }) {
  const zh = useLocale((s) => s.locale === 'zh')
  const layout = useStore((s) => s.layout)
  const setLayout = useStore((s) => s.setLayout)
  const storeOrtho = useStore((s) => s.ortho)
  const storeToggleOrtho = useStore((s) => s.toggleOrtho)
  const viewRequest = useStore((s) => s.viewRequest)
  const fitAll = useStore((s) => s.fitAll)
  const grid = useStore((s) => s.grid)
  const toggleGrid = useStore((s) => s.toggleGrid)
  const displayMode = useStore((s) => s.displayMode)
  const setDisplayMode = useStore((s) => s.setDisplayMode)

  const viewportBg = useLayoutStore((s) => s.viewportBg)
  const setViewportBg = useLayoutStore((s) => s.setViewportBg)

  const gridPlace = useGridPlace()
  const showWebGL = viewportEnabled(typeof window !== 'undefined' ? window.location.search : '')
  const software = isSoftwareWebGL()
  const count = LAYOUT_VIEWS[layout].length
  const paneHosts = useRef<(HTMLDivElement | null)[]>([])
  const [renderable, setRenderable] = useState(true)

  const [panes, setPanes] = useState<Pane[]>(() =>
    LAYOUT_VIEWS[layout].map((name) =>
      withView({ request: { name: 'fit', n: 0 }, view: name, ortho: storeOrtho, autoOrtho: false }, name),
    ),
  )
  const [active, setActive] = useState(0)

  useEffect(() => {
    const update = () => setRenderable(paneHosts.current.slice(0, count).some(visibleViewport))
    update()
    document.addEventListener('visibilitychange', update)
    const observer = typeof ResizeObserver === 'undefined' ? null : new ResizeObserver(update)
    paneHosts.current.slice(0, count).forEach((el) => el && observer?.observe(el))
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
        return [{ ...kept }]
      }
      return LAYOUT_VIEWS[layout].map((name, i) =>
        withView(
          { request: { name: 'fit', n: n + i - 1 }, view: name, ortho: prev[i]?.ortho ?? storeOrtho, autoOrtho: prev[i]?.autoOrtho ?? false },
          name,
        ),
      )
    })
    setActive(0)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layout])

  const requestView = useCallback(
    (name: ViewName) => setPanes((prev) => prev.map((p, i) => (i === active ? withView(p, name) : p))),
    [active],
  )

  const lastStoreRequest = useRef(viewRequest.n)
  useEffect(() => {
    if (viewRequest.n === lastStoreRequest.current) return
    lastStoreRequest.current = viewRequest.n
    requestView(viewRequest.name)
  }, [viewRequest, requestView])

  const lastFitAll = useRef(fitAll)
  useEffect(() => {
    if (fitAll === lastFitAll.current) return
    lastFitAll.current = fitAll
    setPanes((prev) => prev.map((p) => withView(p, p.view)))
  }, [fitAll])

  const toggleOrtho = useCallback(() => {
    const ortho = !(panes[active] ?? panes[0]).ortho
    setPanes((prev) => prev.map((p, i) => (i === active ? { ...p, ortho, autoOrtho: false } : p)))
    if (layout === 'one' && ortho !== useStore.getState().ortho) storeToggleOrtho()
  }, [panes, active, layout, storeToggleOrtho])

  const keysActive = useCallback(
    () => !document.querySelector('.modal-backdrop, .studio-modal-backdrop, .cmd-backdrop') && !useViewer.getState().open,
    [],
  )
  useViewKeys(requestView, toggleOrtho, keysActive)

  const down = useRef<[number, number] | null>(null)
  const bg = BG_MAP[viewportBg]
  const current = panes[active] ?? panes[0]

  return (
    <div className="studio-vp" data-testid="studio-viewport" data-vp-bg={viewportBg}>
      {showWebGL ? (
        <div className={`studio-vp-grid layout-${layout}`}>
          {panes.slice(0, count).map((pane, idx) => (
            <div
              key={idx}
              ref={(el) => {
                paneHosts.current[idx] = el
              }}
              className={`studio-vp-pane${count > 1 && active === idx ? ' is-active-multi' : ''}`}
              onPointerDownCapture={() => {
                if (active !== idx) setActive(idx)
              }}
            >
              <Canvas
                frameloop={renderable ? 'demand' : 'never'}
                dpr={software ? 1 : [1, 2]}
                resize={{ scroll: false, debounce: 0 }}
                gl={{ antialias: !software, preserveDrawingBuffer: false, powerPreference: 'high-performance' }}
                camera={{ position: [12, -12, 8], fov: 35, near: 0.05, far: 5000 }}
                onPointerDown={(e) => {
                  down.current = [e.clientX, e.clientY]
                }}
                onPointerMissed={(e) => {
                  const d = down.current
                  if (performance.now() - gizmoInteraction.pressedAt < 1000) return
                  if (e.button === 0 && !isToggleClick(e) && d && Math.hypot(e.clientX - d[0], e.clientY - d[1]) <= 4) {
                    void api.pick('')
                  }
                }}
                onCreated={({ gl }) => {
                  gl.domElement.addEventListener('webglcontextlost', (ev) => ev.preventDefault())
                }}
              >
                <Scene
                  ortho={pane.ortho}
                  active={active === idx}
                  request={pane.request}
                  gridPlace={gridPlace}
                  bgHex={bg.hex}
                  lightBg={bg.light}
                  extraContent={<CpFieldMesh />}
                  onRotate={() => {
                    if (pane.autoOrtho) {
                      setPanes((prev) =>
                        prev.map((p, i) => (i === idx ? { ...p, ortho: false, autoOrtho: false } : p)),
                      )
                    }
                  }}
                  onAxisView={(v) => requestView(v)}
                />
              </Canvas>
            </div>
          ))}
        </div>
      ) : (
        <div className="studio-vp-pane" style={{ background: bg.hex }} />
      )}

      {/* Minimalist Top-Left View & Backdrop Controls */}
      <div className="vp-hud-tl">
        <button
          type="button"
          className="vp-hud-btn"
          title={zh ? '居中适配模型 (F)' : 'Fit model (F)'}
          onClick={() => requestView('fit')}
        >
          {zh ? '适配' : 'Fit'}
        </button>
        <button
          type="button"
          className={`vp-hud-btn${current.ortho ? ' is-active' : ''}`}
          title={zh ? '切换正交/透视 (5)' : 'Toggle Ortho / Persp'}
          onClick={toggleOrtho}
        >
          {current.ortho ? (zh ? '正交' : 'Ortho') : zh ? '透视' : 'Persp'}
        </button>
        <button
          type="button"
          className={`vp-hud-btn${displayMode === 'wire' ? ' is-active' : ''}`}
          title={zh ? '切换实体/线框' : 'Toggle shaded / wire'}
          onClick={() =>
            setDisplayMode(displayMode === 'both' ? 'shaded' : displayMode === 'shaded' ? 'wire' : 'both')
          }
        >
          {displayMode === 'wire' ? (zh ? '线框' : 'Wire') : displayMode === 'shaded' ? (zh ? '实体' : 'Solid') : zh ? '实体+线' : 'Both'}
        </button>
        <button
          type="button"
          className={`vp-hud-btn${grid ? ' is-active' : ''}`}
          title={zh ? '开关网格' : 'Toggle grid'}
          onClick={toggleGrid}
        >
          {zh ? '网格' : 'Grid'}
        </button>
        <button
          type="button"
          className={`vp-hud-btn${layout !== 'one' ? ' is-active' : ''}`}
          title={zh ? '切换单视口/四视口' : 'Toggle single / quad viewport'}
          onClick={() => setLayout(layout === 'one' ? 'four' : 'one')}
        >
          {layout === 'one' ? '1×1' : '2×2'}
        </button>

        <span className="vp-hud-sep" aria-hidden="true" />

        <div className="vp-bg-swatches" role="group" aria-label={zh ? '画布背景' : 'Canvas background'}>
          {(['dark', 'studio', 'paper'] as const).map((k) => (
            <button
              key={k}
              type="button"
              className={`vp-bg-swatch${viewportBg === k ? ' is-active' : ''}`}
              style={{ background: BG_MAP[k].hex }}
              title={zh ? BG_MAP[k].titleZh : BG_MAP[k].titleEn}
              aria-label={zh ? BG_MAP[k].titleZh : BG_MAP[k].titleEn}
              data-testid={`vp-bg-${k}`}
              onClick={() => setViewportBg(k)}
            />
          ))}
        </div>
      </div>

      <TransformHud />
      <CpFieldHud />
      <FloatingActionPill snapshot={snapshot} />
    </div>
  )
}
