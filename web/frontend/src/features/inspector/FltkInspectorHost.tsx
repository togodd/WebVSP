/**
 * Native FLTK Inspector Host (Multi-Window Docking & Split View):
 * Mounts REAL OpenVSP FLTK <MirrorWindow /> instances at 1:1 native scale (never CSS-scaled!),
 * synchronizing resizable FLTK windows with ResizeObserver while respecting minimum native width.
 * Supports multiple simultaneously docked native windows (tab strip + side-by-side/stacked split)
 * plus one-click Undock to FloatingWindow and native ResultsMgr CSV export.
 */
import { useEffect, useRef } from 'react'
import { Button } from '../../design-system/primitives'
import { displayLabel, useLocale } from '../../i18n'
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
  const zh = useLocale((s) => s.locale === 'zh')
  const activeDockedWinId = useLayoutStore((s) => s.activeDockedWinId)
  const dockSplit = useLayoutStore((s) => s.dockSplit)
  const setActiveDockedWin = useLayoutStore((s) => s.setActiveDockedWin)
  const setWindowDock = useLayoutStore((s) => s.setWindowDock)
  const toggleDockSplit = useLayoutStore((s) => s.toggleDockSplit)

  const primary =
    (activeDockedWinId !== null ? windows.find((w) => w.id === activeDockedWinId) : undefined) ??
    windows[windows.length - 1]
  const secondary =
    dockSplit && windows.length >= 2
      ? windows.find((w) => w.id !== primary?.id)
      : undefined
  const resultsWin =
    primary && isNativeResultsScreen(primary.screen, primary.title)
      ? primary
      : secondary && isNativeResultsScreen(secondary.screen, secondary.title)
        ? secondary
        : undefined

  return (
    <div className="fltk-inspector" data-testid="fltk-inspector">
      <div className="fltk-inspector-bar">
        <span className="fltk-inspector-title">
          {primary
            ? displayLabel(primary.title || primary.screen)
            : zh
              ? '参数面板'
              : 'Parameters'}
        </span>
        <div className="fltk-inspector-actions">
          {resultsWin && <NativeResultsCsvButton screen={resultsWin.screen} title={resultsWin.title} compact />}
          {windows.length >= 2 && (
            <Button
              variant={dockSplit ? 'accent' : 'ghost'}
              size="xs"
              data-testid="fltk-dock-split-btn"
              title={zh ? '同时分屏显示 2 个已停靠的原生窗口' : 'Show 2 docked native windows simultaneously'}
              onClick={toggleDockSplit}
            >
              {zh ? '双窗' : 'Dual'}
            </Button>
          )}
          {primary && (
            <Button
              variant="ghost"
              size="xs"
              data-testid="fltk-undock-btn"
              title={zh ? '弹出为独立浮动窗口（可与多窗并排操作）' : 'Undock to floating window (for multi-window side-by-side)'}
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
                onClick={() => setActiveDockedWin(w.id)}
              >
                <span className="fltk-dock-tab-label">{displayLabel(w.title || w.screen)}</span>
                <button
                  type="button"
                  className="fltk-dock-tab-btn"
                  title={zh ? '浮动窗口' : 'Undock'}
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
                  title={zh ? '关闭窗口' : 'Close'}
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
          <div className="fltk-inspector-split" data-testid="fltk-inspector-split">
            <div className="fltk-inspector-pane">
              <div className="fltk-pane-minihead">
                <span>{displayLabel(primary.title || primary.screen)}</span>
                <button
                  type="button"
                  className="fltk-dock-tab-btn"
                  title={zh ? '浮动' : 'Undock'}
                  onClick={() => setWindowDock(primary.id, 'floating')}
                >
                  ↗
                </button>
              </div>
              <div className="fltk-inspector-scroll">
                <NativeMirrorSurface key={primary.id} win={primary} />
              </div>
            </div>
            <div className="fltk-inspector-pane">
              <div className="fltk-pane-minihead">
                <span>{displayLabel(secondary.title || secondary.screen)}</span>
                <button
                  type="button"
                  className="fltk-dock-tab-btn"
                  title={zh ? '浮动' : 'Undock'}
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
              {zh
                ? '在左侧「结构」树或 3D 视口中点击任意部件，即可编辑 OpenVSP 原生参数。'
                : 'Select any component in the Structure tree or 3D viewport to edit its OpenVSP parameters.'}
            </div>
            <div style={{ marginTop: 12 }}>
              <Button variant="subtle" size="xs" onClick={() => openVehicleScreen()}>
                {zh ? '打开整机参数 (Vehicle)' : 'Open Vehicle Settings'}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
