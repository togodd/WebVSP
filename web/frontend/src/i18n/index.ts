import { useEffect } from 'react'
import { create } from 'zustand'
import { labelText, parseSymbol } from '../mirror/fltk'
import { EN } from './strings_en'
import { ZH } from './strings_zh'
import { VSP_ZH } from './vspDict'
import { MODEL_ZH } from './modelZh'
import { ANALYSIS_ZH } from './analysisZh'

// Keep established shared terminology when screen dictionaries contain the same key.
const MIRROR_ZH: Record<string, string> = { ...MODEL_ZH, ...ANALYSIS_ZH, ...VSP_ZH }

export type Locale = 'en' | 'zh'

const KEY = 'webvsp-locale'

function initialLocale(): Locale {
  try {
    const v = localStorage.getItem(KEY)
    if (v === 'zh' || v === 'en') return v
  } catch {
    /* storage unavailable */
  }
  try {
    if (navigator.language.toLowerCase().startsWith('zh')) return 'zh'
  } catch {
    /* ignore */
  }
  return 'en'
}

interface LocaleState {
  locale: Locale
  setLocale: (l: Locale) => void
}

export const useLocale = create<LocaleState>((set) => ({
  locale: initialLocale(),
  setLocale: (locale) => {
    try {
      localStorage.setItem(KEY, locale)
    } catch {
      /* storage unavailable */
    }
    set({ locale })
  },
}))

/** Keep <html lang> in step with the chosen language. */
export function useLocaleLang() {
  const locale = useLocale((s) => s.locale)
  useEffect(() => {
    try {
      document.documentElement.lang = locale === 'zh' ? 'zh-CN' : 'en'
    } catch {
      /* ignore */
    }
  }, [locale])
}

const STRINGS: Record<Locale, Record<string, string>> = { en: EN, zh: ZH }

/** WebVSP's own chrome: t('view.fit'). Missing keys fall back to English, then the key. */
export function t(key: string, params?: Record<string, string | number>): string {
  const locale = useLocale.getState().locale
  const table = STRINGS[locale] ?? EN
  let s = table[key] ?? EN[key] ?? key
  if (params) for (const [k, v] of Object.entries(params)) s = s.replaceAll(`{${k}}`, String(v))
  return s
}

/** Hook version: re-renders the component when the language changes. */
export function useT(): (key: string, params?: Record<string, string | number>) => string {
  useLocale((s) => s.locale)
  return t
}

/**
 * An OpenVSP mirrored label for display. Logic comparisons elsewhere keep using the raw
 * English labelText(); only rendering goes through here so Blender keys, View menu routing,
 * "Kill Solver" detection and hidden-item filtering are unaffected.
 */
export function displayLabel(raw: string | undefined): string {
  if (!raw) return ''
  const sym = parseSymbol(raw)
  if (sym) return sym.glyph
  const plain = labelText(raw)
  if (useLocale.getState().locale !== 'zh') return plain
  if (!plain) return ''
  const exact = MIRROR_ZH[plain]
  if (exact !== undefined) return exact
  // Preserve ellipses (which signal that a dialog will open) and surrounding whitespace.
  const match = /^(\s*)(.*?)(\.\.\.|…)?(\s*)$/.exec(plain)
  if (!match) return plain
  const translated = MIRROR_ZH[match[2]]
  return translated === undefined ? plain : `${match[1]}${translated}${match[3] ?? ''}${match[4]}`
}

/** A full-sentence prompt message for display; unknown sentences stay in English. */
export function displayMessage(msg: string | undefined): string {
  if (!msg) return ''
  if (useLocale.getState().locale !== 'zh') return msg
  const exact = MIRROR_ZH[msg]
  if (exact !== undefined) return exact
  // These messages interpolate file names; preserve the user-supplied portion verbatim.
  const exportError = /^File export failed\nFile: ([^\n]+)$/.exec(msg)
  if (exportError) return `文件导出失败\n文件：${exportError[1]}`
  const uniqueName = /^([^\n]+) is not unique, use ([^\n]+) instead\?$/.exec(msg)
  if (uniqueName) return `${uniqueName[1]} 不是唯一名称，是否改用 ${uniqueName[2]}？`
  return msg
}

const GEOM_TYPE_ZH: Record<string, string> = {
  WING: '机翼',
  FUSELAGE: '机身',
  POD: '短舱',
  PROP: '螺旋桨',
  PROPELLER: '螺旋桨',
  STACK: '堆叠体',
  BODYOFREVOLUTION: '回转体',
  BOR: '回转体',
  ELLIPSOID: '椭球体',
  HUMAN: '人体模型',
  GEAR: '起落架',
  BLANK: '基准点',
  HINGE: '铰链',
  CONFORMAL: '保形体',
  DISK: '作动盘',
  DUCT: '涵道',
  ROUTING: '管线路径',
  AUXILIARY: '辅助体',
  AUX: '辅助体',
  COBRA: '整流罩',
  WIREFRAME: '线框体',
  PTCLOUD: '点云',
  PTS: '点云',
  NGONMESH: '网格体',
  NGON: '网格体',
  MESH: '网格体',
  SUBSURFACE: '子面',
  CUSTOM: '自定义部件',
  VEHICLE: '整机',
}

const GEOM_TYPE_EN: Record<string, string> = {
  WING: 'Wing',
  FUSELAGE: 'Fuselage',
  POD: 'Pod',
  PROP: 'Propeller',
  PROPELLER: 'Propeller',
  STACK: 'Stack',
  BODYOFREVOLUTION: 'Body of Rev',
  BOR: 'Body of Rev',
  ELLIPSOID: 'Ellipsoid',
  HUMAN: 'Human',
  GEAR: 'Landing Gear',
  BLANK: 'Blank',
  HINGE: 'Hinge',
  CONFORMAL: 'Conformal',
  DISK: 'Disk',
  DUCT: 'Duct',
  ROUTING: 'Routing',
  AUXILIARY: 'Auxiliary',
  AUX: 'Auxiliary',
  COBRA: 'Cobra',
  WIREFRAME: 'Wireframe',
  PTCLOUD: 'Point Cloud',
  PTS: 'Point Cloud',
  NGONMESH: 'Mesh',
  NGON: 'Mesh',
  MESH: 'Mesh',
  SUBSURFACE: 'Subsurface',
  CUSTOM: 'Custom',
  VEHICLE: 'Vehicle',
}

/** Localized display label for OpenVSP native geometry type names (case-insensitive). */
export function geomTypeLabel(type: string, zh?: boolean): string {
  const isZh = zh ?? useLocale.getState().locale === 'zh'
  const key = type.trim().toUpperCase().replace(/[\s_-]+/g, '')
  const map = isZh ? GEOM_TYPE_ZH : GEOM_TYPE_EN
  return map[key] ?? type
}
