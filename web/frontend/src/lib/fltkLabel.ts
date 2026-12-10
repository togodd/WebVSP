/**
 * Pure FLTK symbol and label-text parser (`@<`, `@2>>`, `&` mnemonics).
 * Kept in `src/lib/` so `src/i18n/` and `src/mirror/` share one canonical
 * implementation without `i18n -> mirror` coupling.
 */

// FLTK symbol labels ("@<", "@2>>", "@-2->"...). Glyphs are for the symbol pointing right
// (keypad direction 6); a direction digit rotates it (see parseSymbol).
const SYMBOLS: Record<string, string> = {
  '>': '\u25B6', '<': '\u25C0', '>>': '\u25B6\u25B6', '<<': '\u25C0\u25C0', '->': '\u2192', '<-': '\u2190',
  '|>': '\u25B6|', '<|': '|\u25C0', '>|': '\u25B6|', '|<': '|\u25C0', '||': '\u2016', '[]': '\u25A0',
  'circle': '\u25CF', 'square': '\u25A0', 'line': '\u2014', 'menu': '\u2630', 'search': '\u2315',
  '+': '+', 'UpArrow': '\u25B2', 'DnArrow': '\u25BC', 'reload': '\u21BB', 'undo': '\u21B6', 'redo': '\u21B7',
  'returnarrow': '\u21B5', 'arrow': '\u2192', 'filenew': '\u2610', 'fileopen': '\u25A1', 'filesave': '\u25A3',
}

// Keypad direction digit -> counter-clockwise rotation in degrees (6 = no rotation).
const DIRECTION: Record<string, number> = { '6': 0, '9': 45, '8': 90, '7': 135, '4': 180, '1': 225, '2': 270, '3': 315, '5': 0 }

export interface FltkSymbol {
  glyph: string
  /** clockwise degrees, for CSS rotate() */
  rotate: number
  flipX: boolean
  flipY: boolean
}

/**
 * Parse an FLTK symbol label: "@" [#] [+|-digit size] [direction digit | 0nnn angle] [$ %] name.
 * Returns null for ordinary text labels.
 */
export function parseSymbol(raw: string | undefined): FltkSymbol | null {
  if (!raw || !raw.startsWith('@') || raw.startsWith('@@')) return null
  let s = raw.slice(1)
  if (s.startsWith('#')) s = s.slice(1)
  if (/^[+-]\d/.test(s)) s = s.slice(2)
  let ccw = 0
  const angle = /^0(\d{3})/.exec(s)
  if (angle) {
    ccw = Number(angle[1])
    s = s.slice(4)
  } else if (/^\d(?=\D)/.test(s)) {
    ccw = DIRECTION[s[0]] ?? 0
    s = s.slice(1)
  }
  let flipX = false
  let flipY = false
  while (s[0] === '$' || s[0] === '%') {
    if (s[0] === '$') flipX = true
    else flipY = true
    s = s.slice(1)
  }
  const glyph = SYMBOLS[s]
  if (!glyph) return null
  return { glyph, rotate: -ccw, flipX, flipY }
}

/** Render an FLTK label as text: '&' shortcut markers removed (preserving literal " & "), symbols as their glyph. */
export function labelText(raw: string | undefined): string {
  if (!raw) return ''
  const sym = parseSymbol(raw)
  if (sym) return sym.glyph
  return raw.replace(/&&|&(?=\S)|@@/g, (match) => (match === '&&' ? '&' : match === '@@' ? '@' : ''))
}
