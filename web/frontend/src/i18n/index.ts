import { useCallback, useEffect } from 'react'
import { create } from 'zustand'
import { labelText, parseSymbol } from '../mirror/fltk'
import { ANALYSIS_ZH } from './analysisZh'
import { CODEMIRROR_ZH } from './codeMirrorZh'
import { MODEL_ZH } from './modelZh'
import { EN, type I18nKey } from './strings_en'
import { ZH } from './strings_zh'
import { VSP_ZH } from './vspDict'

export type { I18nKey }

// Keep established shared terminology when screen dictionaries contain the same key.
const MIRROR_ZH: Record<string, string> = { ...MODEL_ZH, ...ANALYSIS_ZH, ...VSP_ZH }

export type Locale = 'en' | 'zh'
export type I18nParams = Record<string, string | number>
export type TranslateFn = (key: I18nKey, params?: I18nParams) => string

export const LOCALE_LABELS: Record<Locale, string> = {
  zh: '中文',
  en: 'English',
}

export function getLocaleTag(locale: Locale = useLocale.getState().locale): string {
  return locale === 'zh' ? 'zh-CN' : 'en-US'
}

export function getCodeMirrorPhrases(locale: Locale = useLocale.getState().locale): Record<string, string> {
  return locale === 'zh' ? CODEMIRROR_ZH : {}
}

/** Pick localized text from backend-supplied bilingual payloads (e.g. PermissionPolicy.domains). */
export function pickLocale(
  value: { zh?: string; en?: string } | undefined | null,
  locale: Locale = useLocale.getState().locale,
): string {
  if (!value) return ''
  return (locale === 'zh' ? value.zh || value.en : value.en || value.zh) ?? ''
}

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

const STRINGS: Record<Locale, Record<I18nKey, string>> = { en: EN, zh: ZH }

/** Pure translation function for projections, services, and non-React helpers. */
export function translate(
  key: I18nKey,
  params?: I18nParams,
  locale: Locale = useLocale.getState().locale,
): string {
  const table = STRINGS[locale] ?? EN
  let s: string = table[key] ?? EN[key] ?? key
  if (params) {
    for (const [k, v] of Object.entries(params)) {
      s = s.replaceAll(`{${k}}`, String(v))
    }
  }
  return s
}

/** WebVSP's own chrome: t('view.fit'). Uses the current store locale. */
export function t(key: I18nKey, params?: I18nParams): string {
  return translate(key, params, useLocale.getState().locale)
}

/** Reactive hook: re-renders and updates its function identity whenever the locale changes. */
export function useT(): TranslateFn {
  const locale = useLocale((s) => s.locale)
  return useCallback((key: I18nKey, params?: I18nParams) => translate(key, params, locale), [locale])
}

/** Searchable bilingual concatenation of EN + ZH strings for CommandPalette / ShortcutsModal filtering. */
export function tSearch(key: I18nKey): string {
  return `${EN[key]} ${ZH[key]}`
}

/** Deferred localized message stored in Zustand stores so switching locale re-renders cleanly. */
export type DeferredMessage = string | { key: I18nKey; params?: I18nParams }

export function deferredMessage(key: I18nKey, params?: I18nParams): DeferredMessage {
  return { key, params }
}

const KNOWN_WORKSPACE_ERRORS_ZH: Record<string, string> = {
  'Expected a VSP3 file path inside /work': '请选择工作区内的 VSP3 文件路径',
  'Model was opened, but no model snapshot is available': '模型已打开，但无法获取模型快照',
  'Model open failed and the model view could not be refreshed; the previous model may have been replaced':
    '打开模型失败且无法刷新视图；原模型可能已被替换',
  'Model was opened, but the model view could not be refreshed': '模型已打开，但无法刷新模型视图',
  'Model file not found in the engine file system': '引擎文件系统中找不到模型文件',
  'File not found in the engine file system': '引擎文件系统中找不到文件',
  'Invalid file name': '无效的文件名',
  'Open cancelled': '已取消打开',
  'Save cancelled': '已取消保存',
}

/** Translate known workspace API errors at render time; preserve unknown engine/browser diagnostics. */
export function workspaceError(error: string, locale: Locale = useLocale.getState().locale): string {
  if (locale !== 'zh') return error
  if (KNOWN_WORKSPACE_ERRORS_ZH[error]) return KNOWN_WORKSPACE_ERRORS_ZH[error]
  return error.replace(/^File not found: /, '找不到文件：')
}

export function renderDeferredMessage(
  message: DeferredMessage,
  locale: Locale = useLocale.getState().locale,
): string {
  if (typeof message === 'string') return workspaceError(message, locale)
  const params = message.params ? { ...message.params } : undefined
  if (params && typeof params.error === 'string') {
    params.error = workspaceError(params.error, locale)
  }
  return translate(message.key, params, locale)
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
export function geomTypeLabel(type: string, locale?: Locale | boolean): string {
  const isZh = typeof locale === 'boolean' ? locale : (locale ?? useLocale.getState().locale) === 'zh'
  const key = type.trim().toUpperCase().replace(/[\s_-]+/g, '')
  const map = isZh ? GEOM_TYPE_ZH : GEOM_TYPE_EN
  return map[key] ?? type
}
