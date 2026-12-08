import { CATALOG_EN } from './dicts/catalogEn'
import { COPILOT_EN } from './dicts/copilotEn'
import { CORE_EN } from './dicts/coreEn'
import { DECK_EN } from './dicts/deckEn'
import { OUTLINER_EN } from './dicts/outlinerEn'
import { STUDIO_EN } from './dicts/studioEn'

/** Canonical English UI dictionary for all WebVSP page chrome (excluding mirrored OpenVSP FLTK labels). */
export const EN = {
  ...CORE_EN,
  ...STUDIO_EN,
  ...OUTLINER_EN,
  ...COPILOT_EN,
  ...DECK_EN,
  ...CATALOG_EN,
} as const

export type I18nKey = keyof typeof EN
