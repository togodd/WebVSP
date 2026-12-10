import { useCallback, useEffect } from 'react'
import { create } from 'zustand'
import { readStorage, writeStorage } from '../lib/storage'
import { labelText, parseSymbol } from '../lib/fltkLabel'
import { ANALYSIS_ZH } from './analysisZh'
import { CODEMIRROR_ZH } from './codeMirrorZh'
import { MIRROR_EXTRA_ZH } from './mirrorExtraZh'
import { MODEL_ZH } from './modelZh'
import { EN, type I18nKey } from './strings_en'
import { ZH } from './strings_zh'
import { VSP_ZH } from './vspDict'

export type { I18nKey }

// Keep established shared terminology, layered with comprehensive Plan-A mirror translations.
const MIRROR_ZH: Record<string, string> = {
  ...MODEL_ZH,
  ...ANALYSIS_ZH,
  ...VSP_ZH,
  ...MIRROR_EXTRA_ZH,
  // Unify geometry type terminology with GEOM_TYPE_ZH
  Stack: '堆叠体',
  BOR: '回转体',
  Blank: '基准点',
}

const MIRROR_ZH_LOWER: Record<string, string> = Object.create(null)
for (const [k, v] of Object.entries(MIRROR_ZH)) {
  const lower = k.toLowerCase()
  if (!(lower in MIRROR_ZH_LOWER)) MIRROR_ZH_LOWER[lower] = v
}

export type Locale = 'en' | 'zh'
export type I18nParams = Record<string, string | number>
export type TranslateFn = (key: I18nKey, params?: I18nParams) => string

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
  const v = readStorage(KEY)
  if (v === 'zh' || v === 'en') return v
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
    writeStorage(KEY, locale)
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

/** Searchable bilingual concatenation of EN + ZH strings for ShortcutsModal filtering. */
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

const RANGE_PARAM_ZH: Record<string, string> = {
  alpha: '迎角 (α)',
  beta: '侧滑角 (β)',
  mach: '马赫数 (Ma)',
  recref: '雷诺数 (Re)',
  rpm: '转速 (RPM)',
  time: '时间',
  vinf: '来流速度 (Vinf)',
  alt: '高度',
}

const RANGE_KIND_ZH: Record<string, string> = {
  start: '起始',
  end: '终止',
  num: '点数',
  delta: '步长',
}

const AXIS_PROP_ZH: Record<string, string> = {
  loc: '位置',
  location: '位置',
  rot: '旋转',
  rotation: '旋转',
  scale: '缩放',
  offset: '偏移',
  min: '最小值',
  max: '最大值',
  ref: '参考',
  center: '中心',
  width: '宽度',
  start: '起始',
  end: '终止',
  axis: '轴',
  plane: '平面',
  delta: '增量',
  shift: '平移',
  sym: '对称',
}

const INDEXED_PREFIX_ZH: Record<string, string> = {
  section: '翼段',
  xsec: '截面',
  sub: '子面',
  set: '集合',
  blade: '桨叶',
  rotor: '旋翼',
  curve: '曲线',
  point: '点',
  part: '零件',
  group: '分组',
  case: '工况',
  mode: '模态',
  plot: '图',
  layer: '铺层',
  station: '站位',
  wing: '机翼',
  surf: '曲面',
  surface: '曲面',
  dim: '尺寸',
  value: '数值',
}

function lookupMirrorCore(core: string): string | undefined {
  const exact = MIRROR_ZH[core]
  if (exact !== undefined) return exact

  // Structured range vectors: "Alpha Start", "Beta End", "Mach Num", "ReCref Start"
  const rangeMatch = /^(Alpha|Beta|Mach|ReCref|RPM|Time|Vinf|Alt)\s+(Start|End|Num|Delta)$/i.exec(core)
  if (rangeMatch) {
    const param = RANGE_PARAM_ZH[rangeMatch[1].toLowerCase()]
    const kind = RANGE_KIND_ZH[rangeMatch[2].toLowerCase()]
    if (param && kind) {
      return rangeMatch[2].toLowerCase() === 'num' ? `${param}点数` : `${kind}${param}`
    }
  }

  // Axis/component prefixed labels: "X Offset", "Global X", "Abs Y", "W Center"
  const axisLead = /^(X|Y|Z|U|V|W)\s+(Loc|Location|Rot|Rotation|Scale|Offset|Min|Max|Ref|Center|Width|Start|End|Axis|Plane|Delta|Shift|Sym)$/i.exec(core)
  if (axisLead) {
    const prop = AXIS_PROP_ZH[axisLead[2].toLowerCase()]
    if (prop) return `${axisLead[1].toUpperCase()} ${prop}`
  }
  const modAxis = /^(Abs|Rel|Global|Comp)\s+(X|Y|Z|XYZ)$/i.exec(core)
  if (modAxis) {
    const mod = modAxis[1].toLowerCase() === 'abs'
      ? '绝对'
      : modAxis[1].toLowerCase() === 'rel'
        ? '相对'
        : modAxis[1].toLowerCase() === 'global'
          ? '全局'
          : '分量'
    return `${mod} ${modAxis[2].toUpperCase()}`
  }

  // Parenthesized unit / file extension suffix: "Airfoil Points (.dat)", "L_ref (m)", "Rough. Ht. (mm)"
  const parenMatch = /^(.+?)\s+(\([^)]+\))$/.exec(core)
  if (parenMatch) {
    const baseTr = MIRROR_ZH[parenMatch[1]] ?? MIRROR_ZH_LOWER[parenMatch[1].toLowerCase()]
    if (baseTr !== undefined) return `${baseTr} ${parenMatch[2]}`
  }

  // Indexed entity labels: "Section 1", "XSec 2", "Dim1"
  const idxMatch = /^(Section|XSec|Sub|Set|Blade|Rotor|Curve|Point|Part|Group|Case|Mode|Plot|Layer|Station|Wing|Surf|Surface|Dim|Value)\s*#?(\d+)$/i.exec(core)
  if (idxMatch) {
    const pfx = INDEXED_PREFIX_ZH[idxMatch[1].toLowerCase()]
    if (pfx) return `${pfx} ${idxMatch[2]}`
  }

  // Case-insensitive fallback for safe enum/keyword tokens
  return MIRROR_ZH_LOWER[core.toLowerCase()]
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
  // Preserve surrounding whitespace and trailing ellipses or colons.
  const match = /^(\s*)(.*?)(\.\.\.|…|:)?(\s*)$/.exec(plain)
  if (!match) return plain
  const normalizedCore = match[2].replace(/\s+/g, ' ').trim()
  if (!normalizedCore) return plain
  const translated = lookupMirrorCore(normalizedCore)
  if (translated === undefined) return plain
  const suffix = match[3] === ':' ? '：' : (match[3] ?? '')
  return `${match[1]}${translated}${suffix}${match[4]}`
}

/** Conservative translator for Fl_Browser cells: exact MIRROR_ZH match only so user geom names & numbers stay untouched. */
export function displayBrowserCell(text: string): string {
  if (!text || useLocale.getState().locale !== 'zh') return text
  const trimmed = text.trim()
  if (!trimmed || /^[\d\s.,:;+\-*/()[\]%eE]+$/.test(trimmed)) return text
  const match = /^(\s*)(.*?)(:)?(\s*)$/.exec(text)
  if (!match) return text
  const core = match[2].replace(/\s+/g, ' ').trim()
  const translated = MIRROR_ZH[core]
  if (translated === undefined) return text
  const suffix = match[3] === ':' ? '：' : ''
  return `${match[1]}${translated}${suffix}${match[4]}`
}

/**
 * Translator for inline SVG `<text>` nodes in OpenVSP `Fl_Table` / `Vsp_Canvas` plots:
 * bypasses FLTK `&` mnemonic / `@` symbol stripping and uses exact/structured matches
 * so user geometry legend names and `"A&B"` strings are never corrupted.
 */
export function displaySvgText(raw: string): string {
  if (!raw || useLocale.getState().locale !== 'zh') return raw
  const trimmed = raw.trim()
  if (!trimmed || /^[\d\s.,:;+\-*/()[\]%eE]+$/.test(trimmed)) return raw
  const match = /^(\s*)(.*?)(:)?(\s*)$/.exec(raw)
  if (!match) return raw
  const core = match[2].replace(/\s+/g, ' ').trim()
  if (!core) return raw
  let translated = MIRROR_ZH[core]
  if (translated === undefined) {
    const paren = /^(.+?)\s+(\([^)]+\))$/.exec(core)
    if (paren && MIRROR_ZH[paren[1]] !== undefined) {
      translated = `${MIRROR_ZH[paren[1]]} ${paren[2]}`
    }
  }
  if (translated === undefined) return raw
  const suffix = match[3] === ':' ? '：' : ''
  return `${match[1]}${translated}${suffix}${match[4]}`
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
