import { create } from 'zustand'
import { AdbFile, parseCases, parsePolar, type AdbCaseInfo, type Polar } from './adb'

export interface ViewerModelVersion {
  epoch: string
  revision: number
}

interface ViewerCandidateVersion {
  projectId: string
  sha256: string
}

export type AdbQuantity = 'cp' | 'cpSteady' | 'cpUnsteady' | 'gamma' | 'shaded'

export interface ViewerDisplayOptions {
  quantity: AdbQuantity
  smooth: boolean
  wireframe: boolean
  wakes: boolean
  wakeSurfaces: boolean
  mirror: boolean
  showCG: boolean
  showAxes: boolean
  manualRange: [number, number] | null
}

/** The VSPAERO 3D aerodynamic field viewer state (shared across R3F <Canvas> panes & HUD). */
interface ViewerState extends ViewerDisplayOptions {
  open: boolean
  name: string
  adb: AdbFile | null
  cases: AdbCaseInfo[]
  /** Coefficients per case, from <model>.polar (if there is one) */
  polar: Polar | null
  modelVersion: ViewerModelVersion | null
  candidateVersion: ViewerCandidateVersion | null
  error: string | null
  onClose: (() => void) | null
  /** Active solution case index (0-based). */
  caseIndex: number
  setCaseIndex: (index: number) => void
  setQuantity: (quantity: AdbQuantity) => void
  setDisplayOption: <K extends keyof ViewerDisplayOptions>(key: K, value: ViewerDisplayOptions[K]) => void
  /** Show results: the .adb bytes, and the .adb.cases and .polar text. */
  show: (name: string, adb: ArrayBuffer, casesText: string, polarText: string, onClose?: () => void, initialCase?: number, modelVersion?: ViewerModelVersion, candidateVersion?: ViewerCandidateVersion) => void
  close: () => void
}

const DEFAULT_OPTIONS: ViewerDisplayOptions = {
  quantity: 'cp',
  smooth: true,
  wireframe: false,
  wakes: true,
  wakeSurfaces: false,
  mirror: false,
  showCG: false,
  showAxes: false,
  manualRange: null,
}

export const useViewer = create<ViewerState>((set, get) => ({
  open: false,
  name: '',
  adb: null,
  cases: [],
  polar: null,
  modelVersion: null,
  candidateVersion: null,
  error: null,
  onClose: null,
  caseIndex: 0,
  ...DEFAULT_OPTIONS,
  setCaseIndex: (index) => {
    const s = get()
    const total = s.adb ? s.adb.caseCount : s.cases.length
    const clamped = total > 0 ? Math.max(0, Math.min(Math.trunc(index), total - 1)) : 0
    set({ caseIndex: clamped })
  },
  setQuantity: (quantity) => set({ quantity, manualRange: null }),
  setDisplayOption: (key, value) => set({ [key]: value } as Partial<ViewerState>),
  show: (name, adb, casesText, polarText, onClose, initialCase = 0, modelVersion, candidateVersion) => {
    get().onClose?.()
    try {
      const adbFile = new AdbFile(adb)
      const cases = parseCases(casesText)
      const total = adbFile.caseCount
      const index = Math.max(0, Math.min(Math.trunc(initialCase), Math.max(0, total - 1)))
      set({
        open: true,
        name,
        adb: adbFile,
        cases,
        polar: parsePolar(polarText),
        modelVersion: modelVersion ?? null,
        candidateVersion: candidateVersion ?? null,
        caseIndex: index,
        error: null,
        onClose: onClose ?? null,
        ...DEFAULT_OPTIONS,
        mirror: Boolean(adbFile.header.symmetry),
      })
    } catch (err) {
      set({
        open: true,
        name,
        adb: null,
        cases: [],
        polar: null,
        modelVersion: null,
        candidateVersion: null,
        caseIndex: 0,
        error: err instanceof Error ? err.message : String(err),
        onClose: onClose ?? null,
        ...DEFAULT_OPTIONS,
      })
    }
  },
  close: () => {
    get().onClose?.()
    set({
      open: false,
      adb: null,
      cases: [],
      polar: null,
      modelVersion: null,
      candidateVersion: null,
      caseIndex: 0,
      error: null,
      onClose: null,
      ...DEFAULT_OPTIONS,
    })
  },
}))
