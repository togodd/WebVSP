/**
 * Native FLTK Inspector Host (Multi-Window Docking & Split View):
 * Mounts REAL OpenVSP FLTK <MirrorWindow /> instances at 1:1 native scale (never CSS-scaled!),
 * synchronizing resizable FLTK windows with ResizeObserver while respecting minimum native width.
 * Supports multiple simultaneously docked native windows (tab strip + side-by-side/stacked split)
 * plus one-click Undock to FloatingWindow and native ResultsMgr CSV export.
 */
import { useEffect, useRef } from 'react'
import { Button, DragResizer } from '../../design-system/primitives'
import { displayLabel, useT } from '../../i18n'
import { geomBrowserLayout, nativeTreeItemClick } from '../../mirror/geomBrowserActions'
import { sendMirror } from '../../mirror/store'
import type { MWindow, TreeItem } from '../../mirror/types'
import { MirrorWindow } from '../../mirror/Window'
import { useLayoutStore } from '../../shell/layoutStore'
import { isNativeResultsScreen } from './nativeResultsCsv'
import { NativeResultsCsvButton } from './NativeResultsCsvButton'
import './inspector.css'

const nativeSize = (win: MWindow) => ({ w: win.dw ?? win.w, h: win.dh ?? win.h })

/** Open OpenVSP's native VSP_VEH_SCREEN by clicking the Vehicle root node (d === 0) in headless GeomBrowser. */
function openVehicleScreen(): boolean {
  const tree = geomBrowserLayout()?.tree
  if (!tree) return false
  const items = (tree.items ?? []) as TreeItem[]
  const rootRow = items.find((it) => it.d === 0)
  if (!rootRow) return false
  nativeTreeItemClick(tree, rootRow, 'label', 0)
  return true
}

function NativeMirrorSurface({ win }: { win: MWindow }) {
  const ref = useRef<HTMLDivElement>(null)
  const { w: nativeWidth, h: nativeHeight } = nativeSize(win)
  const { id, w, h, rs, closing } = win

  useEffect(() => {
    const el = ref.current
    if (!el || closing || !rs) return
    let timer: ReturnType<typeof setTimeout>
    const observer = new ResizeObserver(([entry]) => {
      clearTimeout(timer)
      const availW = Math.floor(entry.contentRect.width)
      const width = Math.max(nativeWidth, availW)
      const height = nativeHeight
      if (width !== w || height !== h) {
        timer = setTimeout(() => sendMirror({ op: 'resize', win: id, w: width, h: height }), 60)
      }
    })
    observer.observe(el)
    return () => {
      observer.disconnect()
      clearTimeout(timer)
    }
  }, [id, w, h, rs, closing, nativeWidth, nativeHeight])

  return (
    <div ref={ref} className="studio-fltk-host right-geometry-native" tabIndex={0}>
      <MirrorWindow win={win} scale={1} />
    </div>
  )
}

export function FltkInspectorHost({ windows }: { windows: MWindow[] }) {
  const t = useT()
  const activeDockedWinId = useLayoutStore((s) => s.activeDockedWinId)
  const secondaryDockedWinId = useLayoutStore((s) => s.secondaryDockedWinId)
  const dockSplitMode = useLayoutStore((s) => s.dockSplitMode)
  const dockSplitRatio = useLayoutStore((s) => s.dockSplitRatio)
  const setActiveDockedWin = useLayoutStore((s) => s.setActiveDockedWin)
  const setSecondaryDockedWin = useLayoutStore((s) => s.setSecondaryDockedWin)
  const setWindowDock = useLayoutStore((s) => s.setWindowDock)
  const setDockSplitMode = useLayoutStore((s) => s.setDockSplitMode)
  const setDockSplitRatio = useLayoutStore((s) => s.setDockSplitRatio)
  const swapDockedPanes = useLayoutStore((s) => s.swapDockedPanes)
  const splitContainerRef = useRef<HTMLDivElement>(null)

  const primary =
    (activeDockedWinId !== null ? windows.find((w) => w.id === activeDockedWinId) : undefined) ??
    windows[windows.length - 1]
  const secondary =
    dockSplitMode !== 'off' && windows.length >= 2
      ? (secondaryDockedWinId !== null && secondaryDockedWinId !== primary?.id
          ? windows.find((w) => w.id === secondaryDockedWinId)
          : undefined) ?? windows.find((w) => w.id !== primary?.id)
      : undefined
  const resultsWin =
    primary && isNativeResultsScreen(primary.screen, primary.title)
      ? primary
      : secondary && isNativeResultsScreen(secondary.screen, secondary.title)
        ? secondary
        : undefined
  const isHorizontal = dockSplitMode === 'horizontal'

  useEffect(() => {
    if (windows.length < 2 && dockSplitMode !== 'off') {
      setDockSplitMode('off')
    }
  }, [windows.length, dockSplitMode, setDockSplitMode])

  return (
    <div className="fltk-inspector" data-testid="fltk-inspector">
      <div className="fltk-inspector-bar">
        <span className="fltk-inspector-title">
          {primary ? displayLabel(primary.title || primary.screen) : t('inspector.parameters')}
        </span>
        <div className="fltk-inspector-actions">
          {resultsWin && <NativeResultsCsvButton screen={resultsWin.screen} title={resultsWin.title} compact />}
          {windows.length >= 2 && (
            <div className="fltk-split-group" role="group" aria-label={t('inspector.splitLayoutAria')}>
              <Button
                variant={dockSplitMode === 'off' ? 'accent' : 'ghost'}
                size="xs"
                data-testid="fltk-dock-split-off"
                title={t('inspector.singlePaneTitle')}
                onClick={() => setDockSplitMode('off')}
              >
                {t('inspector.singlePane')}
              </Button>
              <Button
                variant={dockSplitMode === 'vertical' ? 'accent' : 'ghost'}
                size="xs"
                data-testid="fltk-dock-split-btn"
                title={t('inspector.splitVTitle')}
                onClick={() => setDockSplitMode(dockSplitMode === 'vertical' ? 'off' : 'vertical')}
              >
                {t('inspector.splitV')}
              </Button>
              <Button
                variant={dockSplitMode === 'horizontal' ? 'accent' : 'ghost'}
                size="xs"
                data-testid="fltk-dock-split-h-btn"
                title={t('inspector.splitHTitle')}
                onClick={() => setDockSplitMode(dockSplitMode === 'horizontal' ? 'off' : 'horizontal')}
              >
                {t('inspector.splitH')}
              </Button>
              {secondary && (
                <Button
                  variant="ghost"
                  size="xs"
                  data-testid="fltk-dock-swap-btn"
                  title={t('inspector.swapPanesTitle')}
                  onClick={() => {
                    if (primary && secondary) {
                      swapDockedPanes(primary.id, secondary.id)
                    } else {
                      swapDockedPanes()
                    }
                  }}
                >
                  ⇄
                </Button>
              )}
            </div>
          )}
          {primary && (
            <Button
              variant="ghost"
              size="xs"
              data-testid="fltk-undock-btn"
              title={t('inspector.undockPrimaryTitle')}
              onClick={() => setWindowDock(primary.id, 'floating')}
            >
              ↗
            </Button>
          )}
        </div>
      </div>

      {windows.length > 1 && (
        <div className="fltk-dock-tabs" data-testid="fltk-dock-tabs" role="tablist">
          {windows.map((w) => {
            const isActive = w.id === primary?.id
            const isSecond = w.id === secondary?.id
            return (
              <div
                key={w.id}
                role="tab"
                aria-selected={isActive || isSecond}
                data-testid={`fltk-dock-tab-${w.id}`}
                className={`fltk-dock-tab${isActive ? ' is-active' : isSecond ? ' is-secondary' : ''}`}
                onClick={() => setActiveDockedWin(w.id, primary?.id ?? null)}
              >
                <span className="fltk-dock-tab-label">{displayLabel(w.title || w.screen)}</span>
                {dockSplitMode !== 'off' && !isActive && !isSecond && (
                  <button
                    type="button"
                    className="fltk-dock-tab-btn"
                    title={t('inspector.showInPane2')}
                    onClick={(e) => {
                      e.stopPropagation()
                      setSecondaryDockedWin(w.id)
                    }}
                  >
                    ②
                  </button>
                )}
                <button
                  type="button"
                  className="fltk-dock-tab-btn"
                  title={t('inspector.undockTabTitle')}
                  onClick={(e) => {
                    e.stopPropagation()
                    setWindowDock(w.id, 'floating')
                  }}
                >
                  ↗
                </button>
                <button
                  type="button"
                  className="fltk-dock-tab-btn"
                  title={t('inspector.closeWindowTitle')}
                  onClick={(e) => {
                    e.stopPropagation()
                    sendMirror({ op: 'close', win: w.id })
                  }}
                >
                  ✕
                </button>
              </div>
            )
          })}
        </div>
      )}

      {primary ? (
        secondary ? (
          <div
            ref={splitContainerRef}
            className={`fltk-inspector-split${isHorizontal ? ' is-horizontal' : ''}`}
            data-testid="fltk-inspector-split"
            data-split-mode={dockSplitMode}
          >
            <div className="fltk-inspector-pane" style={{ flex: `0 0 ${(dockSplitRatio * 100).toFixed(2)}%` }}>
              <div className="fltk-pane-minihead">
                <span>{displayLabel(primary.title || primary.screen)}</span>
                <button
                  type="button"
                  className="fltk-dock-tab-btn"
                  title={t('inspector.undockShort')}
                  onClick={() => setWindowDock(primary.id, 'floating')}
                >
                  ↗
                </button>
              </div>
              <div className="fltk-inspector-scroll">
                <NativeMirrorSurface key={primary.id} win={primary} />
              </div>
            </div>
            <DragResizer
              orientation={isHorizontal ? 'vertical' : 'horizontal'}
              className="fltk-split-resizer"
              ariaLabel={t('inspector.resizeSplitAria')}
              onDelta={(delta) => {
                const el = splitContainerRef.current
                if (!el) return
                const total = isHorizontal ? el.clientWidth : el.clientHeight
                if (total > 40) {
                  setDockSplitRatio(useLayoutStore.getState().dockSplitRatio + delta / total)
                }
              }}
            />
            <div className="fltk-inspector-pane" style={{ flex: '1 1 0%' }}>
              <div className="fltk-pane-minihead">
                <span>{displayLabel(secondary.title || secondary.screen)}</span>
                <button
                  type="button"
                  className="fltk-dock-tab-btn"
                  title={t('inspector.undockShort')}
                  onClick={() => setWindowDock(secondary.id, 'floating')}
                >
                  ↗
                </button>
              </div>
              <div className="fltk-inspector-scroll">
                <NativeMirrorSurface key={secondary.id} win={secondary} />
              </div>
            </div>
          </div>
        ) : (
          <div className="fltk-inspector-scroll">
            <NativeMirrorSurface key={primary.id} win={primary} />
          </div>
        )
      ) : (
        <div className="fltk-inspector-scroll">
          <div className="fltk-inspector-empty">
            <div>
              {t('inspector.emptyHint')}
            </div>
            <div style={{ marginTop: 12 }}>
              <Button variant="subtle" size="xs" onClick={() => openVehicleScreen()}>
                {t('inspector.openVehicleSettings')}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
