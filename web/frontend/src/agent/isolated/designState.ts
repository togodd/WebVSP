import type { DesignReadback, DesignStation } from './types'
export interface DesignBuildState {
  refs: Map<string, string>
  ids: Set<string>
  types: string[]
  checks: { id: string; name: string; value: number }[]
  airfoilChecks: { geometry: string; section: DesignStation; shape: number }[]
  readback: DesignReadback[]
  geometryNames: Map<string, string>
}
