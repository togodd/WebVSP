import { CATALOG_ZH } from './dicts/catalogZh'
import { COPILOT_ZH } from './dicts/copilotZh'
import { CORE_ZH } from './dicts/coreZh'
import { DECK_ZH } from './dicts/deckZh'
import { OUTLINER_ZH } from './dicts/outlinerZh'
import { STUDIO_ZH } from './dicts/studioZh'
import type { I18nKey } from './strings_en'

/** Canonical Simplified Chinese UI dictionary — compile-time key parity enforced against EN. */
export const ZH: Record<I18nKey, string> = {
  ...CORE_ZH,
  ...STUDIO_ZH,
  ...OUTLINER_ZH,
  ...COPILOT_ZH,
  ...DECK_ZH,
  ...CATALOG_ZH,
}
