/**
 * Studio Layout Store:
 * - Persists workspace preset, panel widths, bottom deck state, right tab, split mode, and 3D canvas background.
 * - Enforces real FLTK minimum native width (>= 448px) when viewing native OpenVSP parameter screens,
 *   while keeping the AI tab light (~316px).
 * - Split side-by-side mode (AI + FLTK) is allowed ONLY when viewport >= 1360px.
 */
import { create } from 'zustand'
import type { DeckPanelId, StudioMode } from './registry'

export type RightTab = 'ai' | 'params'
export type ViewportBg = 'dark' | 'studio' | 'paper'
export type MobileDrawer = 'none' | 'left' | 'right'
export type KeymapScheme = 'studio' | 'openvsp' | 'blender'
export type DockSplitMode = 'off' | 'vertical' | 'horizontal'

export const MIN_LEFT_W = 196
export const MAX_LEFT_W = 340
export const DEFAULT_LEFT_W = 224

export const MIN_RIGHT_AI_W = 292
export const MAX_RIGHT_AI_W = 460
export const DEFAULT_RIGHT_AI_W = 320

export const MIN_RIGHT_PARAMS_W = 448
export const MAX_RIGHT_PARAMS_W = 640
export const MAX_RIGHT_PARAMS_HORIZONTAL_W = 1080
export const DEFAULT_RIGHT_PARAMS_W = 464

export const MIN_SPLIT_VIEWPORT_W = 1360

export const MIN_DECK_H = 160
export const MAX_DECK_H = 480
export const DEFAULT_DECK_H = 228

const STORAGE_KEY = 'webvsp-studio-layout-v1'

interface PersistedLayout {
  mode: StudioMode
  leftWidth: number
  rightAiWidth: number
  rightParamsWidth: number
  deckHeight: number
  activeDeckTab: DeckPanelId
  viewportBg: ViewportBg
  keymap: KeymapScheme
  tokenPriceInputPerM: number
  tokenPriceOutputPerM: number
}

function loadPersisted(): Partial<PersistedLayout> {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (!raw) return {}
    return JSON.parse(raw) as Partial<PersistedLayout>
  } catch {
    return {}
  }
}

function savePersisted(s: PersistedLayout) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(s))
  } catch {
    /* ignore */
  }
}

const clamp = (v: number, min: number, max: number) => Math.max(min, Math.min(max, Math.round(v)))

interface LayoutState extends PersistedLayout {
  leftOpen: boolean
  rightOpen: boolean
  rightTab: RightTab
  splitRight: boolean
  deckOpen: boolean
  commandPaletteOpen: boolean
  settingsOpen: boolean
  shortcutsOpen: boolean
  cadExportOpen: boolean
  starterLibraryOpen: boolean
  mobileDrawer: MobileDrawer
  dockOverrides: Record<number, 'docked' | 'floating'>
  activeDockedWinId: number | null
  secondaryDockedWinId: number | null
  dockSplitMode: DockSplitMode
  dockSplitRatio: number

  setMode: (mode: StudioMode) => void
  setLeftWidth: (w: number) => void
  setRightWidth: (w: number) => void
  setDeckHeight: (h: number) => void
  setLeftOpen: (open: boolean) => void
  setRightOpen: (open: boolean) => void
  setRightTab: (tab: RightTab) => void
  toggleSplitRight: (viewportWidth?: number) => void
  setDeckOpen: (open: boolean, tab?: DeckPanelId) => void
  setActiveDeckTab: (tab: DeckPanelId) => void
  setViewportBg: (bg: ViewportBg) => void
  setKeymap: (keymap: KeymapScheme) => void
  setTokenPricing: (inputPerM: number, outputPerM: number) => void
  resetLayout: () => void
  setCommandPaletteOpen: (open: boolean) => void
  setSettingsOpen: (open: boolean) => void
  setShortcutsOpen: (open: boolean) => void
  setCadExportOpen: (open: boolean) => void
  setStarterLibraryOpen: (open: boolean) => void
  setMobileDrawer: (drawer: MobileDrawer) => void
  setWindowDock: (winId: number, mode: 'docked' | 'floating') => void
  setActiveDockedWin: (winId: number | null, prevPrimaryId?: number | null) => void
  setSecondaryDockedWin: (winId: number | null) => void
  setDockSplitMode: (mode: DockSplitMode) => void
  setDockSplitRatio: (ratio: number) => void
  swapDockedPanes: (primaryId?: number, secondaryId?: number) => void
  focusAi: () => void
  focusParams: () => void
}

const initial = loadPersisted()

export const useLayoutStore = create<LayoutState>((set, get) => {
  const persist = () => {
    const s = get()
    savePersisted({
      mode: s.mode,
      leftWidth: s.leftWidth,
      rightAiWidth: s.rightAiWidth,
      rightParamsWidth: s.rightParamsWidth,
      deckHeight: s.deckHeight,
      activeDeckTab: s.activeDeckTab,
      viewportBg: s.viewportBg,
      keymap: s.keymap,
      tokenPriceInputPerM: s.tokenPriceInputPerM,
      tokenPriceOutputPerM: s.tokenPriceOutputPerM,
    })
  }

  return {
    mode: initial.mode ?? 'codesign',
    leftWidth: clamp(initial.leftWidth ?? DEFAULT_LEFT_W, MIN_LEFT_W, MAX_LEFT_W),
    rightAiWidth: clamp(initial.rightAiWidth ?? DEFAULT_RIGHT_AI_W, MIN_RIGHT_AI_W, MAX_RIGHT_AI_W),
    rightParamsWidth: clamp(initial.rightParamsWidth ?? DEFAULT_RIGHT_PARAMS_W, MIN_RIGHT_PARAMS_W, MAX_RIGHT_PARAMS_W),
    deckHeight: clamp(initial.deckHeight ?? DEFAULT_DECK_H, MIN_DECK_H, MAX_DECK_H),
    activeDeckTab: initial.activeDeckTab ?? 'constraints',
    viewportBg: initial.viewportBg ?? 'dark',
    keymap: initial.keymap ?? 'studio',
    tokenPriceInputPerM: typeof initial.tokenPriceInputPerM === 'number' && Number.isFinite(initial.tokenPriceInputPerM) ? Math.max(0, initial.tokenPriceInputPerM) : 0,
    tokenPriceOutputPerM: typeof initial.tokenPriceOutputPerM === 'number' && Number.isFinite(initial.tokenPriceOutputPerM) ? Math.max(0, initial.tokenPriceOutputPerM) : 0,

    leftOpen: true,
    rightOpen: true,
    rightTab: 'ai',
    splitRight: false,
    // Bottom Engineering Deck is collapsed by default to keep 70%+ calm 3D canvas
    deckOpen: false,
    commandPaletteOpen: false,
    settingsOpen: false,
    shortcutsOpen: false,
    cadExportOpen: false,
    starterLibraryOpen: false,
    mobileDrawer: 'none',
    dockOverrides: {},
    activeDockedWinId: null,
    secondaryDockedWinId: null,
    dockSplitMode: 'off',
    dockSplitRatio: 0.5,

    setMode: (mode) => {
      if (mode === 'design') {
        set({ mode, leftOpen: true, rightOpen: true, rightTab: 'params', splitRight: false, deckOpen: false })
      } else if (mode === 'aero') {
        set({ mode, leftOpen: true, rightOpen: true, rightTab: 'ai', deckOpen: true, activeDeckTab: 'constraints' })
      } else {
        set({ mode, leftOpen: true, rightOpen: true, rightTab: 'ai', deckOpen: false })
      }
      persist()
    },

    setLeftWidth: (w) => {
      set({ leftWidth: clamp(w, MIN_LEFT_W, MAX_LEFT_W) })
      persist()
    },

    setRightWidth: (w) => {
      const s = get()
      if (s.rightTab === 'params') {
        const maxW = s.dockSplitMode === 'horizontal' ? MAX_RIGHT_PARAMS_HORIZONTAL_W : MAX_RIGHT_PARAMS_W
        set({ rightParamsWidth: clamp(w, MIN_RIGHT_PARAMS_W, maxW) })
      } else {
        set({ rightAiWidth: clamp(w, MIN_RIGHT_AI_W, MAX_RIGHT_AI_W) })
      }
      persist()
    },

    setDeckHeight: (h) => {
      set({ deckHeight: clamp(h, MIN_DECK_H, MAX_DECK_H) })
      persist()
    },

    setLeftOpen: (leftOpen) => set({ leftOpen }),
    setRightOpen: (rightOpen) => set({ rightOpen }),

    setRightTab: (rightTab) => set({ rightTab, rightOpen: true, splitRight: false }),

    toggleSplitRight: (viewportWidth = typeof window !== 'undefined' ? window.innerWidth : 1440) => {
      if (viewportWidth < MIN_SPLIT_VIEWPORT_W) {
        set({ splitRight: false })
        return
      }
      set((s) => ({ splitRight: !s.splitRight, rightOpen: true }))
    },

    setDeckOpen: (deckOpen, tab) => {
      set((s) => ({ deckOpen, activeDeckTab: tab ?? s.activeDeckTab }))
      persist()
    },

    setActiveDeckTab: (activeDeckTab) => {
      set({ activeDeckTab, deckOpen: true })
      persist()
    },

    setViewportBg: (viewportBg) => {
      set({ viewportBg })
      persist()
    },

    setKeymap: (keymap) => {
      set({ keymap })
      persist()
    },

    setTokenPricing: (tokenPriceInputPerM, tokenPriceOutputPerM) => {
      set({
        tokenPriceInputPerM: Number.isFinite(tokenPriceInputPerM) ? Math.max(0, tokenPriceInputPerM) : 0,
        tokenPriceOutputPerM: Number.isFinite(tokenPriceOutputPerM) ? Math.max(0, tokenPriceOutputPerM) : 0,
      })
      persist()
    },

    resetLayout: () => {
      set({
        mode: 'codesign',
        leftWidth: DEFAULT_LEFT_W,
        rightAiWidth: DEFAULT_RIGHT_AI_W,
        rightParamsWidth: DEFAULT_RIGHT_PARAMS_W,
        deckHeight: DEFAULT_DECK_H,
        leftOpen: true,
        rightOpen: true,
        rightTab: 'ai',
        splitRight: false,
        deckOpen: false,
        dockOverrides: {},
        dockSplitMode: 'off',
        secondaryDockedWinId: null,
        dockSplitRatio: 0.5,
      })
      persist()
    },

    setCommandPaletteOpen: (commandPaletteOpen) => set({ commandPaletteOpen }),
    setSettingsOpen: (settingsOpen) => set({ settingsOpen }),
    setShortcutsOpen: (shortcutsOpen) => set({ shortcutsOpen }),
    setCadExportOpen: (cadExportOpen) => set({ cadExportOpen }),
    setStarterLibraryOpen: (starterLibraryOpen) => set({ starterLibraryOpen }),
    setMobileDrawer: (mobileDrawer) => set({ mobileDrawer }),
    setWindowDock: (winId, mode) =>
      set((s) => ({
        dockOverrides: { ...s.dockOverrides, [winId]: mode },
        activeDockedWinId: mode === 'docked' ? winId : s.activeDockedWinId === winId ? null : s.activeDockedWinId,
        secondaryDockedWinId: mode === 'floating' && s.secondaryDockedWinId === winId ? null : s.secondaryDockedWinId,
      })),
    setActiveDockedWin: (activeDockedWinId, prevPrimaryId) =>
      set((s) => ({
        activeDockedWinId,
        secondaryDockedWinId:
          activeDockedWinId !== null && s.secondaryDockedWinId === activeDockedWinId
            ? (s.activeDockedWinId ?? prevPrimaryId ?? null)
            : s.secondaryDockedWinId,
      })),
    setSecondaryDockedWin: (secondaryDockedWinId) =>
      set((s) => ({
        secondaryDockedWinId:
          secondaryDockedWinId === s.activeDockedWinId ? s.secondaryDockedWinId : secondaryDockedWinId,
      })),
    setDockSplitMode: (dockSplitMode) => {
      set((s) => ({
        dockSplitMode,
        rightParamsWidth:
          dockSplitMode === 'horizontal'
            ? clamp(Math.max(s.rightParamsWidth, 780), MIN_RIGHT_PARAMS_W, MAX_RIGHT_PARAMS_HORIZONTAL_W)
            : clamp(s.rightParamsWidth, MIN_RIGHT_PARAMS_W, MAX_RIGHT_PARAMS_W),
      }))
      persist()
    },
    setDockSplitRatio: (ratio) =>
      set({ dockSplitRatio: Math.max(0.25, Math.min(0.75, Number.isFinite(ratio) ? ratio : 0.5)) }),
    swapDockedPanes: (primaryId, secondaryId) =>
      set((s) => ({
        activeDockedWinId: secondaryId ?? s.secondaryDockedWinId,
        secondaryDockedWinId: primaryId ?? s.activeDockedWinId,
      })),

    focusAi: () => {
      const narrow = typeof window !== 'undefined' && window.innerWidth < 960
      set({ rightOpen: true, rightTab: 'ai', ...(narrow ? { mobileDrawer: 'right' as const } : {}) })
    },

    focusParams: () => {
      const narrow = typeof window !== 'undefined' && window.innerWidth < 960
      set({ rightOpen: true, rightTab: 'params', ...(narrow ? { mobileDrawer: 'right' as const } : {}) })
    },
  }
})
