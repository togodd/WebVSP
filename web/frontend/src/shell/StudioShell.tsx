import { useEffect, useRef, useState, type ReactNode } from 'react'
import { Button, DragResizer } from '../design-system/primitives'
import type { StudioSnapshot } from '../domain/projection/selectStudioState'
import { displayLabel, useT } from '../i18n'
import { sendMirror } from '../mirror/store'
import type { MWindow } from '../mirror/types'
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
  dockedWindows: MWindow[]
  floatingWindows: MWindow[]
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
  dockedWindows,
  floatingWindows,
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
  const outlinerWidth = useLayoutStore((s) => s.leftWidth)
  const wingAiWidth = useLayoutStore((s) => s.rightAiWidth)
  const wingParamsWidth = useLayoutStore((s) => s.rightParamsWidth)
  const activeWingTab = useLayoutStore((s) => s.rightTab)
  const activeDockedWinId = useLayoutStore((s) => s.activeDockedWinId)
  const splitWing = useLayoutStore((s) => s.splitRight)
  const mobileDrawer = useLayoutStore((s) => s.mobileDrawer)

  const setOutlinerWidth = useLayoutStore((s) => s.setLeftWidth)
  const setWingWidth = useLayoutStore((s) => s.setRightWidth)
  const setWingTab = useLayoutStore((s) => s.setRightTab)
  const setActiveDockedWin = useLayoutStore((s) => s.setActiveDockedWin)
  const setWindowDock = useLayoutStore((s) => s.setWindowDock)
  const toggleSplitWing = useLayoutStore((s) => s.toggleSplitRight)
  const setMobileDrawer = useLayoutStore((s) => s.setMobileDrawer)

  const [viewportW, setViewportW] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth : 1440,
  )

  useEffect(() => {
    const onResize = () => {
      const w = window.innerWidth
      setViewportW(w)
      if (w < MIN_SPLIT_VIEWPORT_W && useLayoutStore.getState().splitRight) {
        toggleSplitWing(w)
      }
      if (w >= 960 && useLayoutStore.getState().mobileDrawer !== 'none') {
        setMobileDrawer('none')
      }
    }
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [toggleSplitWing, setMobileDrawer])

  // Auto-focus newly opened docked FLTK dialogs (initialized with mount-time IDs so mount never hijacks AI or pops mobile drawer)
  const seenDockedIdsRef = useRef<Set<number> | null>(null)
  useEffect(() => {
    const currentIds = new Set(dockedWindows.map((w) => w.id))
    if (seenDockedIdsRef.current === null) {
      seenDockedIdsRef.current = currentIds
      return
    }
    const prevSeen = seenDockedIdsRef.current
    const newlyOpened = dockedWindows.filter((w) => !prevSeen.has(w.id))
    seenDockedIdsRef.current = currentIds

    if (newlyOpened.length > 0) {
      const newest = newlyOpened[newlyOpened.length - 1]
      // The engine can finish opening a dialog after the user has already
      // started composing or moved into the portalled parameter picker.
      if (document.activeElement?.closest('.composer, .pin-picker, .studio-unified-tab.is-ai')) return
      useLayoutStore.getState().focusParams(newest.id)
    } else if (dockedWindows.length === 0) {
      const st = useLayoutStore.getState()
      if (st.rightTab === 'params' || st.splitRight) {
        st.setRightTab('ai')
      }
    }
  }, [dockedWindows])

  const primaryDocked =
    (activeDockedWinId !== null ? dockedWindows.find((w) => w.id === activeDockedWinId) : undefined) ??
    dockedWindows[dockedWindows.length - 1] ??
    null

  const canSplit = viewportW >= MIN_SPLIT_VIEWPORT_W && dockedWindows.length > 0
  const effectiveSplit = splitWing && canSplit
  const showingParams = dockedWindows.length > 0 && (effectiveSplit || activeWingTab === 'params')

  const maxWingAvail = Math.max(MIN_RIGHT_PARAMS_W, viewportW - (leftOpen ? outlinerWidth : 0) - 260)
  const rawWingWidth =
    activeWingTab === 'params' && dockedWindows.length > 0
      ? Math.min(MAX_RIGHT_PARAMS_W, Math.max(MIN_RIGHT_PARAMS_W, wingParamsWidth))
      : wingAiWidth
  const computedWingWidth = effectiveSplit
    ? Math.min(maxWingAvail, Math.max(320 + MIN_RIGHT_PARAMS_W, Math.min(840, Math.floor(viewportW * 0.56))))
    : Math.min(maxWingAvail, rawWingWidth)

  const showAiUnreadDot = snapshot.hasUnresolvedInterrupt && !effectiveSplit && showingParams

  return (
    <div className="studio-root" data-phase={snapshot.phase}>
      <StudioTopbar overflowMenu={overflowMenu} historyControls={historyControls} />

      <div className="studio-body">
        <div
          className={`studio-drawer-backdrop${mobileDrawer !== 'none' ? ' is-open' : ''}`}
          onClick={() => setMobileDrawer('none')}
        />

        {/* LEFT WING: Unified single-row tabs (AI + open docked FLTK mirrored dialogs) */}
        {rightOpen && (
          <>
            <aside
              className={`studio-wing${mobileDrawer === 'left' ? ' is-mobile-open' : ''}`}
              style={{ width: computedWingWidth }}
              aria-label={t('studio.shell.rightWingAria')}
              data-testid="studio-left-wing"
            >
              <div className="studio-wing-head">
                <div className="studio-unified-tabs" role="tablist" data-testid="unified-wing-tabs">
                  <button
                    type="button"
                    role="tab"
                    aria-selected={effectiveSplit || !showingParams}
                    className={`studio-unified-tab is-ai${effectiveSplit || !showingParams ? ' is-active' : ''}`}
                    data-testid="agent-open"
                    onClick={() => setWingTab('ai')}
                  >
                    <span className="studio-tab-spark" aria-hidden="true">✦</span>
                    <span>AI</span>
                    {showAiUnreadDot && (
                      <span
                        className="studio-right-unread"
                        title={t('studio.shell.unreadInterrupt')}
                      />
                    )}
                  </button>

                  {dockedWindows.map((w) => {
                    const isWinActive = showingParams && primaryDocked?.id === w.id
                    return (
                      <div
                        key={w.id}
                        data-testid={`fltk-dock-tab-${w.id}`}
                        className={`studio-unified-tab${isWinActive ? ' is-active' : ''}`}
                      >
                        <button
                          type="button"
                          role="tab"
                          aria-selected={isWinActive}
                          className="studio-unified-tab-main"
                          onClick={() => setActiveDockedWin(w.id)}
                        >
                          <span className="studio-unified-tab-label">{displayLabel(w.title || w.screen)}</span>
                        </button>
                        <button
                          type="button"
                          className="studio-unified-tab-act"
                          title={t('inspector.undockTabTitle')}
                          data-testid={`fltk-undock-tab-${w.id}`}
                          onClick={() => setWindowDock(w.id, 'floating')}
                        >
                          ↗
                        </button>
                        <button
                          type="button"
                          className="studio-unified-tab-act"
                          title={t('inspector.closeWindowTitle')}
                          data-testid={`fltk-close-tab-${w.id}`}
                          onClick={() => sendMirror({ op: 'close', win: w.id })}
                        >
                          ✕
                        </button>
                      </div>
                    )
                  })}
                </div>

                {canSplit && (
                  <Button
                    variant={effectiveSplit ? 'accent' : 'ghost'}
                    size="xs"
                    data-testid="right-tab-split"
                    title={t('studio.shell.splitTitle')}
                    onClick={() => toggleSplitWing(viewportW)}
                  >
                    {t('studio.shell.split')}
                  </Button>
                )}
              </div>

              <div className="studio-wing-body">
                {effectiveSplit ? (
                  <>
                    <div className="studio-wing-pane is-split-ai">{copilot}</div>
                    <div className="studio-wing-pane is-split-fltk">{inspector}</div>
                  </>
                ) : showingParams ? (
                  <div className="studio-wing-pane">{inspector}</div>
                ) : (
                  <div className="studio-wing-pane">{copilot}</div>
                )}
              </div>
            </aside>

            {!effectiveSplit && (
              <DragResizer
                orientation="vertical"
                className="studio-wing-resizer"
                ariaLabel={t('studio.shell.resizeRight')}
                onDelta={(dx) => {
                  const s = useLayoutStore.getState()
                  const maxAvail = Math.max(MIN_RIGHT_PARAMS_W, viewportW - (s.leftOpen ? s.leftWidth : 0) - 260)
                  const target = s.rightTab === 'params' && dockedWindows.length > 0 ? 'params' : 'ai'
                  const liveW =
                    target === 'params'
                      ? Math.min(MAX_RIGHT_PARAMS_W, Math.max(MIN_RIGHT_PARAMS_W, s.rightParamsWidth))
                      : s.rightAiWidth
                  setWingWidth(Math.min(maxAvail, liveW + dx), target)
                }}
              />
            )}
          </>
        )}

        {/* CENTER STAGE: 3D Viewport + 2-Tab Bottom Engineering Deck */}
        <main className="studio-center">
          <div className="studio-viewport-slot">{viewport}</div>
          <div className="studio-deck-slot">{deck}</div>
        </main>

        {/* RIGHT RAIL: Model Structure Tree & Workspace Files */}
        {leftOpen && (
          <>
            <DragResizer
              orientation="vertical"
              className="studio-outliner-resizer"
              ariaLabel={t('studio.shell.resizeLeft')}
              onDelta={(dx) => setOutlinerWidth(useLayoutStore.getState().leftWidth - dx)}
            />
            <div
              className={`studio-outliner${mobileDrawer === 'right' ? ' is-mobile-open' : ''}`}
              style={{ width: outlinerWidth }}
              data-testid="studio-right-outliner"
            >
              {outliner}
            </div>
          </>
        )}

        <NativeWindowsHost floating={floatingWindows} mainWin={mainWindow} />
      </div>

      {settingsModal}
    </div>
  )
}
