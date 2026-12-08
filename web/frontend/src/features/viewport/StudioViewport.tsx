import { Canvas } from '@react-three/fiber'
import { useCallback, useEffect, useRef, useState } from 'react'
import { useCandidateView } from '../../agent/candidateView'
import { api } from '../../api/client'
import type { StudioSnapshot } from '../../domain/projection/selectStudioState'
import { useLocale } from '../../i18n'
import { useMirror } from '../../mirror/store'
import { useLayoutStore, type ViewportBg } from '../../shell/layoutStore'
import { useStore, type Layout, type ViewName } from '../../store'
import { useViewKeys } from '../../viewport/camera'
import { useGridPlace } from '../../viewport/GroundGrid'
import { Scene, type BoxSelectRequest } from '../../viewport/PaneCanvas'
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
    () => !document.querySelector('.modal-backdrop, .studio-modal-backdrop, .cmd-backdrop'),
    [],
  )
  useViewKeys(requestView, toggleOrtho, keysActive)

  const down = useRef<[number, number] | null>(null)
  const pickMode = useMirror((s) => s.viewState?.pickMode ?? 'none')
  const activeClipCount = useMirror((s) => (s.viewState?.clip ?? []).filter((c) => c[0]).length)
  const compareOverlays = useCandidateView((s) => s.compareOverlays)
  const toggleCompareOverlay = useCandidateView((s) => s.toggleCompareOverlay)
  const removeCompareOverlay = useCandidateView((s) => s.removeCompareOverlay)
  const clearCompareOverlays = useCandidateView((s) => s.clearCompareOverlays)
  const [boxSelectMode, setBoxSelectMode] = useState(false)
  const [boxDrag, setBoxDrag] = useState<{ paneIdx: number; x0: number; y0: number; x1: number; y1: number } | null>(null)
  const [boxSelectReq, setBoxSelectReq] = useState<BoxSelectRequest | null>(null)
  const boxSeq = useRef(0)
  const [pinningOverlay, setPinningOverlay] = useState(false)
  const bg = BG_MAP[viewportBg]
  const current = panes[active] ?? panes[0]

  // Blender-style 'B' key toggles 3D box-select mode (Escape cancels)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.tagName === 'SELECT' || target.isContentEditable)) {
        return
      }
      if (document.querySelector('.modal-backdrop, .studio-modal-backdrop, .cmd-backdrop')) return
      if ((e.key === 'b' || e.key === 'B') && !e.ctrlKey && !e.metaKey && !e.altKey) {
        if (useLayoutStore.getState().keymap === 'openvsp') return
        e.preventDefault()
        setBoxSelectMode((v) => !v)
      } else if (e.key === 'Escape' && boxSelectMode) {
        e.preventDefault()
        e.stopPropagation()
        setBoxSelectMode(false)
        setBoxDrag(null)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [boxSelectMode])

  const pinCurrentAsCompareOverlay = useCallback(async () => {
    const tree = useStore.getState().tree
    if (!tree?.geoms.length || pinningOverlay) return
    setPinningOverlay(true)
    try {
      const shownIds = tree.geoms.filter((g) => g.shown).map((g) => g.id)
      const meshes: ArrayBuffer[] = []
      for (const gid of shownIds) {
        try {
          meshes.push(await api.mesh(gid))
        } catch {
          /* skip non-surface geoms like Blank */
        }
      }
      if (meshes.length > 0) {
        const revLabel = `${tree.fileName || (zh ? '当前快照' : 'Snapshot')} r${tree.rev}`
        useCandidateView.getState().addCompareOverlay({
          label: revLabel,
          digest: `live_r${tree.rev}_${Date.now()}`,
          meshes,
        })
      }
    } finally {
      setPinningOverlay(false)
    }
  }, [pinningOverlay, zh])

  const pickBanner =
    pickMode === 'measure_vertex'
      ? zh
        ? '测量拾取模式：请在 3D 模型表面点击目标点'
        : 'Measure Pick: click a surface point on the 3D model'
      : pickMode === 'measure_location'
        ? zh
          ? '测量标注定位：请点击 3D 视口任意位置放置标尺/探针标签'
          : 'Measure Label: click anywhere in the 3D viewport to place label offset'
        : pickMode === 'cor'
          ? zh
            ? '设置旋转中心 (COR)：请点击 3D 模型表面一点'
            : 'Set Rotation Center (COR): click a point on the 3D model'
          : pickMode === 'view_normal'
            ? zh
              ? '法向视角 (View Normal To)：请点击模型表面一点'
              : 'View Normal To: click a surface point on the 3D model'
            : pickMode === 'routing'
              ? zh
                ? '布线路径拾取 (Routing)：请点击 3D 模型表面点'
                : 'Routing Pick: click a surface point on the 3D model'
              : null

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
              style={boxSelectMode ? { cursor: 'crosshair' } : undefined}
              onPointerDownCapture={(e) => {
                if (active !== idx) setActive(idx)
                if (boxSelectMode && e.button === 0) {
                  e.stopPropagation()
                  e.preventDefault()
                  const rect = e.currentTarget.getBoundingClientRect()
                  const x = e.clientX - rect.left
                  const y = e.clientY - rect.top
                  e.currentTarget.setPointerCapture(e.pointerId)
                  setBoxDrag({ paneIdx: idx, x0: x, y0: y, x1: x, y1: y })
                }
              }}
              onPointerMoveCapture={(e) => {
                if (!boxDrag || boxDrag.paneIdx !== idx) return
                e.stopPropagation()
                const rect = e.currentTarget.getBoundingClientRect()
                setBoxDrag((prev) =>
                  prev ? { ...prev, x1: e.clientX - rect.left, y1: e.clientY - rect.top } : null,
                )
              }}
              onPointerUpCapture={(e) => {
                if (!boxDrag || boxDrag.paneIdx !== idx) return
                e.stopPropagation()
                const rect = e.currentTarget.getBoundingClientRect()
                const x1 = e.clientX - rect.left
                const y1 = e.clientY - rect.top
                const seq = ++boxSeq.current
                setBoxSelectReq({
                  seq,
                  paneIdx: idx,
                  x0: boxDrag.x0,
                  y0: boxDrag.y0,
                  x1,
                  y1,
                  append: e.shiftKey,
                })
                setBoxDrag(null)
                setBoxSelectMode(false)
              }}
            >
              {boxDrag && boxDrag.paneIdx === idx && (
                <div
                  data-testid="vp-box-marquee"
                  style={{
                    position: 'absolute',
                    left: Math.min(boxDrag.x0, boxDrag.x1),
                    top: Math.min(boxDrag.y0, boxDrag.y1),
                    width: Math.abs(boxDrag.x1 - boxDrag.x0),
                    height: Math.abs(boxDrag.y1 - boxDrag.y0),
                    border: '1px solid #38bdf8',
                    background: 'rgba(56, 189, 248, 0.16)',
                    pointerEvents: 'none',
                    zIndex: 30,
                  }}
                />
              )}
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
                  if (useMirror.getState().viewState?.pickMode && useMirror.getState().viewState!.pickMode !== 'none') return
                  if (performance.now() - gizmoInteraction.pressedAt < 1000) return
                  if (e.button === 0 && !isToggleClick(e) && d && Math.hypot(e.clientX - d[0], e.clientY - d[1]) <= 4) {
                    void api.pick('')
                  }
                }}
                onCreated={({ gl, invalidate }) => {
                  gl.localClippingEnabled = true
                  gl.domElement.addEventListener('webglcontextlost', (ev) => ev.preventDefault())
                  gl.domElement.addEventListener('webglcontextrestored', () => invalidate())
                }}
              >
                <Scene
                  paneIdx={idx}
                  ortho={pane.ortho}
                  active={active === idx}
                  request={pane.request}
                  gridPlace={gridPlace}
                  bgHex={bg.hex}
                  lightBg={bg.light}
                  extraContent={<CpFieldMesh />}
                  boxSelectReq={boxSelectReq}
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
        <button
          type="button"
          data-testid="vp-box-select-btn"
          className={`vp-hud-btn${boxSelectMode ? ' is-active' : ''}`}
          title={zh ? '3D 框选多部件 (B，按住 Shift 追加)' : '3D Box Select (B, hold Shift to append)'}
          onClick={() => setBoxSelectMode((v) => !v)}
        >
          {zh ? '框选' : 'Box'}
        </button>
        <button
          type="button"
          data-testid="vp-pin-overlay-btn"
          className={`vp-hud-btn${compareOverlays.length > 0 ? ' is-active' : ''}`}
          disabled={pinningOverlay}
          title={zh ? '定格当前几何作为半透明对比叠加层（支持多方案叠加）' : 'Pin current geometry as translucent overlay for multi-geometry comparison'}
          onClick={() => void pinCurrentAsCompareOverlay()}
        >
          {zh ? '叠加' : 'Overlay'}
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

      {pickBanner && (
        <div
          data-testid="vp-pick-mode-banner"
          role="status"
          style={{
            position: 'absolute',
            top: 44,
            left: '50%',
            transform: 'translateX(-50%)',
            zIndex: 25,
            padding: '5px 12px',
            borderRadius: 999,
            fontSize: 12,
            background: 'rgba(217, 119, 6, 0.92)',
            color: '#fff',
            fontWeight: 500,
            boxShadow: '0 4px 14px rgba(0,0,0,0.4)',
            pointerEvents: 'none',
          }}
        >
          {pickBanner}
        </div>
      )}

      {activeClipCount > 0 && (
        <div
          data-testid="vp-clip-active-badge"
          style={{
            position: 'absolute',
            top: 10,
            right: 12,
            zIndex: 20,
            padding: '3px 8px',
            borderRadius: 999,
            fontSize: 11,
            background: 'rgba(30, 41, 59, 0.88)',
            border: '1px solid rgba(56, 189, 248, 0.5)',
            color: '#bae6fd',
            pointerEvents: 'none',
          }}
        >
          {zh ? `剖切面激活 (${activeClipCount})` : `Clipping Active (${activeClipCount})`}
        </div>
      )}

      {compareOverlays.length > 0 && (
        <div
          data-testid="vp-compare-overlays"
          style={{
            position: 'absolute',
            left: 10,
            bottom: 14,
            zIndex: 20,
            display: 'flex',
            flexWrap: 'wrap',
            alignItems: 'center',
            gap: 6,
            padding: '5px 8px',
            borderRadius: 8,
            background: 'rgba(15, 23, 42, 0.88)',
            border: '1px solid var(--border-subtle)',
            fontSize: 11,
            color: 'var(--text-primary)',
          }}
        >
          <span style={{ color: 'var(--text-muted)', fontSize: 10 }}>
            {zh ? '叠加对比' : 'Overlays'} ({compareOverlays.length})
          </span>
          {compareOverlays.map((ov) => (
            <span
              key={ov.id}
              data-testid={`vp-overlay-chip-${ov.id}`}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 4,
                padding: '2px 6px',
                borderRadius: 999,
                border: `1px solid ${ov.color}`,
                opacity: ov.visible ? 1 : 0.45,
                background: 'rgba(255,255,255,0.04)',
              }}
            >
              <span style={{ width: 7, height: 7, borderRadius: '50%', background: ov.color }} />
              <button
                type="button"
                onClick={() => toggleCompareOverlay(ov.id)}
                style={{ background: 'none', border: 'none', color: 'inherit', cursor: 'pointer', padding: 0, fontSize: 11 }}
              >
                {ov.label}
              </button>
              <button
                type="button"
                aria-label="Remove overlay"
                onClick={() => removeCompareOverlay(ov.id)}
                style={{ background: 'none', border: 'none', color: 'var(--text-muted)', cursor: 'pointer', padding: 0, fontSize: 10 }}
              >
                ✕
              </button>
            </span>
          ))}
          <button
            type="button"
            onClick={clearCompareOverlays}
            style={{ background: 'none', border: 'none', color: 'var(--text-muted)', cursor: 'pointer', fontSize: 10 }}
          >
            {zh ? '清空' : 'Clear'}
          </button>
        </div>
      )}

      <TransformHud />
      <CpFieldHud />
      <FloatingActionPill snapshot={snapshot} />
    </div>
  )
}
