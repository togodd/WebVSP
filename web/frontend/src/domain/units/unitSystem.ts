/**
 * Project-level Unit System (SI / Imperial) with exact NIST/ISO conversion factors
 * and unit-aware input parsing (always canonical SI underneath; round-trip error < 1e-12).
 */
import { create } from 'zustand'

export type UnitSystem = 'si' | 'imperial'

const STORAGE_KEY = 'webvsp.project.unitSystem'

// Exact NIST / ISO conversion factors (to SI)
export const M_PER_FT = 0.3048
export const M_PER_IN = 0.0254
export const M_PER_NMI = 1852
export const M2_PER_FT2 = M_PER_FT * M_PER_FT // 0.09290304
export const KG_PER_LB = 0.45359237
export const MPS_PER_KT = M_PER_NMI / 3600 // 0.5144444444444445
export const MPS_PER_MPH = 0.44704
export const MPS_PER_FPS = M_PER_FT
export const N_PER_LBF = 4.4482216152605
export const PA_PER_PSF = N_PER_LBF / M2_PER_FT2 // 47.88025898033584
export const NM_PER_FTLBF = N_PER_LBF * M_PER_FT // 1.3558179483314004
export const W_PER_HP = 745.6998715822702

interface ConversionRule {
  imperialUnit: string
  /** Multiply SI value by this factor to obtain Imperial value. */
  siToImperial: number
}

const SI_RULES: Record<string, ConversionRule> = {
  m: { imperialUnit: 'ft', siToImperial: 1 / M_PER_FT },
  km: { imperialUnit: 'nmi', siToImperial: 1000 / M_PER_NMI },
  'm2': { imperialUnit: 'ft²', siToImperial: 1 / M2_PER_FT2 },
  'm^2': { imperialUnit: 'ft²', siToImperial: 1 / M2_PER_FT2 },
  'm²': { imperialUnit: 'ft²', siToImperial: 1 / M2_PER_FT2 },
  kg: { imperialUnit: 'lb', siToImperial: 1 / KG_PER_LB },
  'm/s': { imperialUnit: 'kt', siToImperial: 1 / MPS_PER_KT },
  pa: { imperialUnit: 'psf', siToImperial: 1 / PA_PER_PSF },
  'n/m^2': { imperialUnit: 'psf', siToImperial: 1 / PA_PER_PSF },
  'n/m2': { imperialUnit: 'psf', siToImperial: 1 / PA_PER_PSF },
  n: { imperialUnit: 'lbf', siToImperial: 1 / N_PER_LBF },
  kn: { imperialUnit: 'lbf', siToImperial: 1000 / N_PER_LBF },
  'n*m': { imperialUnit: 'ft·lbf', siToImperial: 1 / NM_PER_FTLBF },
  'n·m': { imperialUnit: 'ft·lbf', siToImperial: 1 / NM_PER_FTLBF },
  'n-m': { imperialUnit: 'ft·lbf', siToImperial: 1 / NM_PER_FTLBF },
  w: { imperialUnit: 'hp', siToImperial: 1 / W_PER_HP },
  kw: { imperialUnit: 'hp', siToImperial: 1000 / W_PER_HP },
}

const INPUT_TO_SI: Record<string, { siUnit: string; toSi: number }> = {
  // length -> m
  m: { siUnit: 'm', toSi: 1 },
  mm: { siUnit: 'm', toSi: 0.001 },
  cm: { siUnit: 'm', toSi: 0.01 },
  km: { siUnit: 'm', toSi: 1000 },
  ft: { siUnit: 'm', toSi: M_PER_FT },
  feet: { siUnit: 'm', toSi: M_PER_FT },
  in: { siUnit: 'm', toSi: M_PER_IN },
  inch: { siUnit: 'm', toSi: M_PER_IN },
  nm: { siUnit: 'm', toSi: M_PER_NMI },
  nmi: { siUnit: 'm', toSi: M_PER_NMI },
  // area -> m^2
  m2: { siUnit: 'm^2', toSi: 1 },
  'm^2': { siUnit: 'm^2', toSi: 1 },
  'm²': { siUnit: 'm^2', toSi: 1 },
  ft2: { siUnit: 'm^2', toSi: M2_PER_FT2 },
  'ft^2': { siUnit: 'm^2', toSi: M2_PER_FT2 },
  'ft²': { siUnit: 'm^2', toSi: M2_PER_FT2 },
  sqft: { siUnit: 'm^2', toSi: M2_PER_FT2 },
  // mass -> kg
  kg: { siUnit: 'kg', toSi: 1 },
  g: { siUnit: 'kg', toSi: 0.001 },
  lb: { siUnit: 'kg', toSi: KG_PER_LB },
  lbs: { siUnit: 'kg', toSi: KG_PER_LB },
  lbm: { siUnit: 'kg', toSi: KG_PER_LB },
  // speed -> m/s
  'm/s': { siUnit: 'm/s', toSi: 1 },
  'km/h': { siUnit: 'm/s', toSi: 1 / 3.6 },
  kph: { siUnit: 'm/s', toSi: 1 / 3.6 },
  kt: { siUnit: 'm/s', toSi: MPS_PER_KT },
  kts: { siUnit: 'm/s', toSi: MPS_PER_KT },
  knot: { siUnit: 'm/s', toSi: MPS_PER_KT },
  mph: { siUnit: 'm/s', toSi: MPS_PER_MPH },
  'ft/s': { siUnit: 'm/s', toSi: MPS_PER_FPS },
  fps: { siUnit: 'm/s', toSi: MPS_PER_FPS },
  // pressure / wing loading -> Pa
  pa: { siUnit: 'Pa', toSi: 1 },
  kpa: { siUnit: 'Pa', toSi: 1000 },
  psf: { siUnit: 'Pa', toSi: PA_PER_PSF },
  'lb/ft2': { siUnit: 'Pa', toSi: PA_PER_PSF },
  'lbf/ft^2': { siUnit: 'Pa', toSi: PA_PER_PSF },
  // force -> N
  n: { siUnit: 'N', toSi: 1 },
  kn: { siUnit: 'N', toSi: 1000 },
  lbf: { siUnit: 'N', toSi: N_PER_LBF },
  // moment -> N·m
  'n*m': { siUnit: 'N·m', toSi: 1 },
  'n·m': { siUnit: 'N·m', toSi: 1 },
  'ft*lbf': { siUnit: 'N·m', toSi: NM_PER_FTLBF },
  'ft·lbf': { siUnit: 'N·m', toSi: NM_PER_FTLBF },
  'ft-lbf': { siUnit: 'N·m', toSi: NM_PER_FTLBF },
  // power -> W
  w: { siUnit: 'W', toSi: 1 },
  kw: { siUnit: 'W', toSi: 1000 },
  hp: { siUnit: 'W', toSi: W_PER_HP },
  // energy -> Wh
  wh: { siUnit: 'Wh', toSi: 1 },
  kwh: { siUnit: 'Wh', toSi: 1000 },
  mj: { siUnit: 'Wh', toSi: 1000 / 3.6 },
  // dimensionless -> 1
  '1': { siUnit: '1', toSi: 1 },
}

function normKey(unit: string): string {
  return unit.trim().toLowerCase().replace(/\s+/g, '')
}

/** Convert a canonical SI number into the active display system (SI passes through unchanged). */
export function convertFromSi(
  value: number,
  siUnit: string,
  system: UnitSystem,
): { value: number; unit: string } {
  const cleanUnit = siUnit.trim()
  if (system === 'si' || !cleanUnit) {
    return { value, unit: cleanUnit }
  }
  const rule = SI_RULES[normKey(cleanUnit)]
  if (!rule) return { value, unit: cleanUnit }
  return { value: value * rule.siToImperial, unit: rule.imperialUnit }
}

/** Return the active display unit symbol for a canonical SI unit string. */
export function displayUnit(siUnit: string, system: UnitSystem): string {
  const cleanUnit = siUnit.trim()
  if (system === 'si' || !cleanUnit) return cleanUnit
  return SI_RULES[normKey(cleanUnit)]?.imperialUnit ?? cleanUnit
}

/**
 * Parse a user-typed value (e.g., `"36 ft"`, `"2200 lb"`, `"120 kt"`, or bare `"15"`)
 * into canonical SI. Bare numbers are interpreted in `defaultSystem` for `expectedSiUnit`.
 */
export function parseToSi(
  raw: string | number,
  expectedSiUnit: string,
  defaultSystem: UnitSystem,
): { siValue: number; parsedUnit: string } | null {
  if (typeof raw === 'number') {
    if (!Number.isFinite(raw)) return null
    const rule = defaultSystem === 'imperial' ? SI_RULES[normKey(expectedSiUnit)] : undefined
    return {
      siValue: rule ? raw / rule.siToImperial : raw,
      parsedUnit: rule ? rule.imperialUnit : expectedSiUnit,
    }
  }
  const trimmed = raw.trim()
  if (!trimmed) return null
  const m = trimmed.match(/^([+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)\s*(.*)$/)
  if (!m) return null
  const num = parseFloat(m[1])
  if (!Number.isFinite(num)) return null
  const unitTok = m[2].trim()
  if (!unitTok) {
    return parseToSi(num, expectedSiUnit, defaultSystem)
  }
  const entry = INPUT_TO_SI[normKey(unitTok)]
  if (!entry) return null
  const expectedEntry = INPUT_TO_SI[normKey(expectedSiUnit)]
  if (expectedEntry) {
    if (entry.siUnit !== expectedEntry.siUnit) return null
    return { siValue: (num * entry.toSi) / expectedEntry.toSi, parsedUnit: unitTok }
  }
  return { siValue: num * entry.toSi, parsedUnit: unitTok }
}

export function formatSiForInput(
  siValue: number,
  siUnit: string,
  system: UnitSystem,
  digits = 5,
): string {
  if (!Number.isFinite(siValue)) return ''
  const conv = convertFromSi(siValue, siUnit, system)
  return Number(conv.value.toPrecision(digits)).toString()
}

/**
 * Convert a bare numeric input string from `prevSystem` to `nextSystem` without
 * disturbing empty strings or values that already carry an explicit unit suffix (e.g. `"6000 ft"`).
 */
export function convertInputString(
  raw: string,
  siUnit: string,
  prevSystem: UnitSystem,
  nextSystem: UnitSystem,
  digits = 5,
): string {
  if (prevSystem === nextSystem) return raw
  const trimmed = raw.trim()
  if (!trimmed) return raw
  if (!/^[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?$/.test(trimmed)) return raw
  const parsed = parseToSi(trimmed, siUnit, prevSystem)
  if (!parsed) return raw
  return formatSiForInput(parsed.siValue, siUnit, nextSystem, digits)
}

export function fmtInSystem(
  value: number | null | undefined,
  siUnit: string,
  system: UnitSystem,
  digits = 4,
): string {
  if (typeof value !== 'number' || !Number.isFinite(value)) return '—'
  const conv = convertFromSi(value, siUnit, system)
  const numStr = Number(conv.value.toPrecision(digits)).toString()
  return conv.unit ? `${numStr} ${conv.unit}` : numStr
}

function loadStoredUnit(): UnitSystem {
  try {
    return localStorage.getItem(STORAGE_KEY) === 'imperial' ? 'imperial' : 'si'
  } catch {
    return 'si'
  }
}

interface UnitStoreState {
  system: UnitSystem
  setSystemLocal: (system: UnitSystem) => void
}

export const useUnitStore = create<UnitStoreState>((set) => ({
  system: loadStoredUnit(),
  setSystemLocal: (system) => {
    try {
      localStorage.setItem(STORAGE_KEY, system)
    } catch {
      /* ignore */
    }
    set({ system })
  },
}))
