import { create } from 'zustand'
import { AdbFile, parseCases, parsePolar, type AdbCaseInfo, type Polar } from './adb'

/** The VSPAERO results viewer (VSPAERO > Launch Viewer). */
interface ViewerState {
  open: boolean
  name: string
  adb: AdbFile | null
  cases: AdbCaseInfo[]
  /** Coefficients per case, from <model>.polar (if there is one) */
  polar: Polar | null
  error: string | null
  onClose: (() => void) | null
  /** Initial case selected when the viewer opens (for example the best-L/D point). */
  caseIndex: number
  setCaseIndex: (index: number) => void
  /** Show results: the .adb bytes, and the .adb.cases and .polar text. */
  show: (name: string, adb: ArrayBuffer, casesText: string, polarText: string, onClose?: () => void, initialCase?: number) => void
  close: () => void
}

export const useViewer = create<ViewerState>((set, get) => ({
  open: false,
  name: '',
  adb: null,
  cases: [],
  polar: null,
  error: null,
  onClose: null,
  caseIndex: 0,
  setCaseIndex: index => set({ caseIndex: index }),
  show: (name, adb, casesText, polarText, onClose, initialCase = 0) => {
    get().onClose?.()
    try {
      const cases = parseCases(casesText)
      const index = Math.max(0, Math.min(Math.trunc(initialCase), Math.max(0, cases.length - 1)))
      set({ open: true, name, adb: new AdbFile(adb), cases, polar: parsePolar(polarText), caseIndex: index, error: null, onClose: onClose ?? null })
    } catch (err) {
      set({ open: true, name, adb: null, cases: [], polar: null, caseIndex: 0, error: err instanceof Error ? err.message : String(err), onClose: onClose ?? null })
    }
  },
  close: () => {
    get().onClose?.()
    set({ open: false, adb: null, cases: [], polar: null, caseIndex: 0, error: null, onClose: null })
  },
}))
