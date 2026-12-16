/**
 * Studio Layout Store:
 * - Persists workspace preset, wing widths, bottom deck state, active tab, split mode, and keymap.
 * - Left Wing hosts unified tabs: pinned AI tab + docked OpenVSP native FLTK dialogs at 1:1 scale.
 * - Right Rail hosts the Outliner (Structure + Files).
 * - Split side-by-side mode (AI + active FLTK dialog) is allowed when viewport >= 1360px.
 */
import { create } from 'zustand'
import { readStorage, writeStorage } from '../lib/storage'
import type { DeckPanelId, StudioMode } from './registry'

export type RightTab = 'ai' | 'params'
export type MobileDrawer = 'none' | 'left' | 'right'
export type KeymapScheme = 'studio' | 'openvsp' | 'blender'
export type SettingsTabId = 'local' | 'provider' | 'permissions' | 'knowledge' | 'skills_memory'

export const MIN_LEFT_W = 196
export const MAX_LEFT_W = 340
export const DEFAULT_LEFT_W = 240

export const MIN_RIGHT_AI_W = 300
export const MAX_RIGHT_AI_W = 500
export const DEFAULT_RIGHT_AI_W = 348

export const MIN_RIGHT_PARAMS_W = 448
export const MAX_RIGHT_PARAMS_W = 680
export const DEFAULT_RIGHT_PARAMS_W = 472

export const MIN_SPLIT_VIEWPORT_W = 1360

export const MIN_DECK_H = 160
export const MAX_DECK_H = 480
export const DEFAULT_DECK_H = 248

const STORAGE_KEY = 'webvsp-studio-layout-v2'

interface PersistedLayout {
  mode: StudioMode
  leftWidth: number
  rightAiWidth: number
  rightParamsWidth: number
  deckHeight: number
  activeDeckTab: DeckPanelId
  keymap: KeymapScheme
  tokenPriceInputPerM: number
  tokenPriceOutputPerM: number
}

function loadPersisted(): Partial<PersistedLayout> {
  try {
    const raw = readStorage(STORAGE_KEY)
    if (!raw) return {}
    const parsed = JSON.parse(raw) as Partial<PersistedLayout>
    if (parsed.activeDeckTab !== 'aero' && parsed.activeDeckTab !== 'python') {
      parsed.activeDeckTab = 'aero'
    }
    return parsed
  } catch {
    return {}
  }
}

function savePersisted(s: PersistedLayout) {
  writeStorage(STORAGE_KEY, JSON.stringify(s))
}

const clamp = (v: number, min: number, max: number) => Math.max(min, Math.min(max, Math.round(v)))

interface LayoutState extends PersistedLayout {
  leftOpen: boolean
  rightOpen: boolean
  rightTab: RightTab
  splitRight: boolean
  deckOpen: boolean
  settingsOpen: boolean
  settingsTab: SettingsTabId
  shortcutsOpen: boolean
  cadExportOpen: boolean
  starterLibraryOpen: boolean
  mobileDrawer: MobileDrawer
  dockOverrides: Record<number, 'docked' | 'floating'>
  activeDockedWinId: number | null

  setMode: (mode: StudioMode) => void
  /** Outliner rail width (now mounted on the Right side). */
  setLeftWidth: (w: number) => void
  /** Primary AI / Params wing width (now mounted on the Left side). */
  setRightWidth: (w: number, target?: RightTab) => void
  setDeckHeight: (h: number) => void
  setLeftOpen: (open: boolean) => void
  setRightOpen: (open: boolean) => void
  setRightTab: (tab: RightTab) => void
  toggleSplitRight: (viewportWidth?: number) => void
  setDeckOpen: (open: boolean, tab?: DeckPanelId) => void
  setActiveDeckTab: (tab: DeckPanelId) => void
  setKeymap: (keymap: KeymapScheme) => void
  setTokenPricing: (inputPerM: number, outputPerM: number) => void
  resetLayout: () => void
  setSettingsOpen: (open: boolean, tab?: SettingsTabId) => void
  setSettingsTab: (tab: SettingsTabId) => void
  setShortcutsOpen: (open: boolean) => void
  setCadExportOpen: (open: boolean) => void
  setStarterLibraryOpen: (open: boolean) => void
  setMobileDrawer: (drawer: MobileDrawer) => void
  setWindowDock: (winId: number, mode: 'docked' | 'floating') => void
  setActiveDockedWin: (winId: number | null) => void
  focusAi: () => void
  focusParams: (winId?: number | null) => void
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
    activeDeckTab: initial.activeDeckTab ?? 'aero',
    keymap: initial.keymap ?? 'studio',
    tokenPriceInputPerM: typeof initial.tokenPriceInputPerM === 'number' && Number.isFinite(initial.tokenPriceInputPerM) ? Math.max(0, initial.tokenPriceInputPerM) : 0,
    tokenPriceOutputPerM: typeof initial.tokenPriceOutputPerM === 'number' && Number.isFinite(initial.tokenPriceOutputPerM) ? Math.max(0, initial.tokenPriceOutputPerM) : 0,

    leftOpen: true,
    rightOpen: true,
    rightTab: 'ai',
    splitRight: false,
    deckOpen: false,
    settingsOpen: false,
    settingsTab: 'local',
    shortcutsOpen: false,
    cadExportOpen: false,
    starterLibraryOpen: false,
    mobileDrawer: 'none',
    dockOverrides: {},
    activeDockedWinId: null,

    setMode: (mode) => {
      if (mode === 'design') {
        set({ mode, leftOpen: true, rightOpen: true, rightTab: 'params', splitRight: false, deckOpen: false })
      } else if (mode === 'aero') {
        set({ mode, leftOpen: true, rightOpen: true, rightTab: 'ai', deckOpen: true, activeDeckTab: 'aero' })
      } else {
        set({ mode, leftOpen: true, rightOpen: true, rightTab: 'ai', deckOpen: false })
      }
      persist()
    },

    setLeftWidth: (w) => {
      set({ leftWidth: clamp(w, MIN_LEFT_W, MAX_LEFT_W) })
      persist()
    },

    setRightWidth: (w, target) => {
      const s = get()
      const kind = target ?? s.rightTab
      if (kind === 'params') {
        set({ rightParamsWidth: clamp(w, MIN_RIGHT_PARAMS_W, MAX_RIGHT_PARAMS_W) })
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
        activeDockedWinId: null,
      })
      persist()
    },

    setSettingsOpen: (settingsOpen, tab) =>
      set((s) => ({ settingsOpen, ...(tab ? { settingsTab: tab } : s.settingsTab ? {} : {}) })),
    setSettingsTab: (settingsTab) => set({ settingsTab }),
    setShortcutsOpen: (shortcutsOpen) => set({ shortcutsOpen }),
    setCadExportOpen: (cadExportOpen) => set({ cadExportOpen }),
    setStarterLibraryOpen: (starterLibraryOpen) => set({ starterLibraryOpen }),
    setMobileDrawer: (mobileDrawer) => set({ mobileDrawer }),
    setWindowDock: (winId, mode) =>
      set((s) => ({
        dockOverrides: { ...s.dockOverrides, [winId]: mode },
        activeDockedWinId: mode === 'docked' ? winId : s.activeDockedWinId === winId ? null : s.activeDockedWinId,
      })),
    setActiveDockedWin: (activeDockedWinId) =>
      set((s) => ({
        activeDockedWinId,
        ...(activeDockedWinId !== null ? { rightOpen: true, rightTab: 'params' as const } : { rightTab: s.rightTab }),
      })),

    focusAi: () => {
      const narrow = typeof window !== 'undefined' && window.innerWidth < 960
      set({ rightOpen: true, rightTab: 'ai', splitRight: false, ...(narrow ? { mobileDrawer: 'left' as const } : {}) })
    },

    focusParams: (winId) => {
      const narrow = typeof window !== 'undefined' && window.innerWidth < 960
      set((s) => ({
        rightOpen: true,
        rightTab: 'params',
        activeDockedWinId: winId !== undefined ? winId : s.activeDockedWinId,
        ...(narrow ? { mobileDrawer: 'left' as const } : {}),
      }))
    },
  }
})
