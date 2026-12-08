import { useEffect, useState, type ReactNode } from 'react'
import { Button, DragResizer } from '../design-system/primitives'
import type { StudioSnapshot } from '../domain/projection/selectStudioState'
import { useT } from '../i18n'
import type { MWindow } from '../mirror/types'
import { CommandPalette } from './CommandPalette'
import {
  MAX_RIGHT_PARAMS_W,
  MIN_RIGHT_PARAMS_W,
  MIN_SPLIT_VIEWPORT_W,
  useLayoutStore,
} from './layoutStore'
import { NativeWindowsHost } from './NativeWindowsHost'
import { StudioTopbar } from './StudioTopbar'
import './studio.css'

export interface StudioShellProps {
  snapshot: StudioSnapshot
  floatingWindows: MWindow[]
  dockedWindowCount?: number
  mainWindow?: MWindow
  overflowMenu: ReactNode
  historyControls?: ReactNode
  outliner: ReactNode
  viewport: ReactNode
  deck: ReactNode
  copilot: ReactNode
  inspector: ReactNode
  settingsModal: ReactNode
}

export function StudioShell({
  snapshot,
  floatingWindows,
  dockedWindowCount = 0,
  mainWindow,
  overflowMenu,
  historyControls,
  outliner,
  viewport,
  deck,
  copilot,
  inspector,
  settingsModal,
}: StudioShellProps) {
  const t = useT()
  const leftOpen = useLayoutStore((s) => s.leftOpen)
  const rightOpen = useLayoutStore((s) => s.rightOpen)
  const leftWidth = useLayoutStore((s) => s.leftWidth)
  const rightAiWidth = useLayoutStore((s) => s.rightAiWidth)
  const rightParamsWidth = useLayoutStore((s) => s.rightParamsWidth)
  const rightTab = useLayoutStore((s) => s.rightTab)
  const splitRight = useLayoutStore((s) => s.splitRight)
  const dockSplitMode = useLayoutStore((s) => s.dockSplitMode)
  const mobileDrawer = useLayoutStore((s) => s.mobileDrawer)

  const setLeftWidth = useLayoutStore((s) => s.setLeftWidth)
  const setRightWidth = useLayoutStore((s) => s.setRightWidth)
  const setRightTab = useLayoutStore((s) => s.setRightTab)
  const toggleSplitRight = useLayoutStore((s) => s.toggleSplitRight)
  const setMobileDrawer = useLayoutStore((s) => s.setMobileDrawer)

  const [viewportW, setViewportW] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth : 1440,
  )

  useEffect(() => {
    const onResize = () => {
      const w = window.innerWidth
      setViewportW(w)
      if (w < MIN_SPLIT_VIEWPORT_W && useLayoutStore.getState().splitRight) {
        toggleSplitRight(w)
      }
      if (w >= 960 && useLayoutStore.getState().mobileDrawer !== 'none') {
        setMobileDrawer('none')
      }
    }
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [toggleSplitRight, setMobileDrawer])

  const canSplit = viewportW >= MIN_SPLIT_VIEWPORT_W
  const effectiveSplit = splitRight && canSplit
  const effectiveDockHorizontal = dockSplitMode === 'horizontal' && dockedWindowCount >= 2
  const maxRightAvail = Math.max(MIN_RIGHT_PARAMS_W, viewportW - (leftOpen ? leftWidth : 0) - 260)

  // Enforce real FLTK minimum native width (>= 448px) when viewing native OpenVSP parameters;
  // widen gracefully when dual-pane horizontal FLTK split has >= 2 docked windows without starving the viewport.
  const rawRightWidth =
    rightTab === 'params'
      ? effectiveDockHorizontal
        ? Math.max(MIN_RIGHT_PARAMS_W, rightParamsWidth)
        : Math.min(MAX_RIGHT_PARAMS_W, Math.max(MIN_RIGHT_PARAMS_W, rightParamsWidth))
      : rightAiWidth
  const computedRightWidth = effectiveSplit
    ? Math.min(maxRightAvail, Math.max(312 + MIN_RIGHT_PARAMS_W, Math.min(820, Math.floor(viewportW * 0.56))))
    : Math.min(maxRightAvail, rawRightWidth)

  const showAiUnreadDot = snapshot.hasUnresolvedInterrupt && !effectiveSplit && rightTab !== 'ai'

  return (
    <div className="studio-root" data-phase={snapshot.phase}>
      <StudioTopbar snapshot={snapshot} overflowMenu={overflowMenu} historyControls={historyControls} />

      <div className="studio-body">
        <div
          className={`studio-drawer-backdrop${mobileDrawer !== 'none' ? ' is-open' : ''}`}
          onClick={() => setMobileDrawer('none')}
        />

        {leftOpen && (
          <>
            <div
              className={`studio-left${mobileDrawer === 'left' ? ' is-mobile-open' : ''}`}
              style={{ width: leftWidth }}
            >
              {outliner}
            </div>
            <DragResizer
              orientation="vertical"
              className="studio-left-resizer"
              ariaLabel={t('studio.shell.resizeLeft')}
              onDelta={(dx) => setLeftWidth(useLayoutStore.getState().leftWidth + dx)}
            />
          </>
        )}

        <main className="studio-center">
          <div className="studio-viewport-slot">{viewport}</div>
          <div className="studio-deck-slot">{deck}</div>
        </main>

        {rightOpen && (
          <>
            {!effectiveSplit && (
              <DragResizer
                orientation="vertical"
                className="studio-right-resizer"
                ariaLabel={t('studio.shell.resizeRight')}
                onDelta={(dx) => {
                  const s = useLayoutStore.getState()
                  const maxAvail = Math.max(MIN_RIGHT_PARAMS_W, viewportW - (s.leftOpen ? s.leftWidth : 0) - 260)
                  const effHoriz = s.dockSplitMode === 'horizontal' && dockedWindowCount >= 2
                  const liveW =
                    s.rightTab === 'params'
                      ? Math.min(
                          maxAvail,
                          effHoriz
                            ? Math.max(MIN_RIGHT_PARAMS_W, s.rightParamsWidth)
                            : Math.min(MAX_RIGHT_PARAMS_W, Math.max(MIN_RIGHT_PARAMS_W, s.rightParamsWidth)),
                        )
                      : Math.min(maxAvail, s.rightAiWidth)
                  setRightWidth(Math.min(maxAvail, liveW - dx))
                }}
              />
            )}
            <aside
              className={`studio-right${mobileDrawer === 'right' ? ' is-mobile-open' : ''}`}
              style={{ width: computedRightWidth }}
              aria-label={t('studio.shell.rightWingAria')}
              data-testid="studio-right-wing"
            >
              <div className="studio-right-head">
                <div className="studio-right-tabs" role="tablist">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={effectiveSplit || rightTab === 'ai'}
                    className={`studio-right-tab${!effectiveSplit && rightTab === 'ai' ? ' is-active' : ''}`}
                    data-testid="agent-open"
                    onClick={() => setRightTab('ai')}
                  >
                    <span>AI</span>
                    {showAiUnreadDot && (
                      <span
                        className="studio-right-unread"
                        title={t('studio.shell.unreadInterrupt')}
                      />
                    )}
                  </button>
                  <button
                    type="button"
                    role="tab"
                    aria-selected={effectiveSplit || rightTab === 'params'}
                    className={`studio-right-tab${!effectiveSplit && rightTab === 'params' ? ' is-active' : ''}`}
                    data-testid="right-tab-params"
                    onClick={() => setRightTab('params')}
                  >
                    <span>{t('studio.shell.paramsTab')}</span>
                  </button>
                </div>

                {canSplit && (
                  <Button
                    variant={effectiveSplit ? 'accent' : 'ghost'}
                    size="xs"
                    data-testid="right-tab-split"
                    title={t('studio.shell.splitTitle')}
                    onClick={() => toggleSplitRight(viewportW)}
                  >
                    {t('studio.shell.split')}
                  </Button>
                )}
              </div>

              <div className="studio-right-body">
                {effectiveSplit ? (
                  <>
                    <div className="studio-right-pane is-split-ai">{copilot}</div>
                    <div className="studio-right-pane is-split-fltk">{inspector}</div>
                  </>
                ) : rightTab === 'ai' ? (
                  <div className="studio-right-pane">{copilot}</div>
                ) : (
                  <div className="studio-right-pane">{inspector}</div>
                )}
              </div>
            </aside>
          </>
        )}

        <NativeWindowsHost floating={floatingWindows} mainWin={mainWindow} />
      </div>

      <CommandPalette />
      {settingsModal}
    </div>
  )
}
