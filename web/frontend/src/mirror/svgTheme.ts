/**
 * Theme-aware inline SVG transformer for mirrored FLTK `Fl_SVG_File_Surface` widgets
 * (`Vsp_Canvas`, `Ca_Axis_`, `Fl_Table`).
 *
 * Replaces blunt CSS `filter: invert(0.88) hue-rotate(180deg)` with crisp inline `<svg>`
 * vector rendering: light FLTK backgrounds/axes map to dark Studio chrome while saturated
 * curve colors preserve their true engineering hue (lifting dark hues for legibility).
 */

const CANVAS_BG = '#11151c'
const AXIS_BG = '#1b2029'
const TABLE_HEADER_BG = '#222834'
const GRID_STROKE = '#303846'
const INK_LIGHT = '#dce3ec'
const INK_MUTED = '#9aa7b8'

interface Rgb {
  r: number
  g: number
  b: number
}

function parseColor(raw: string | null | undefined): Rgb | null {
  if (!raw) return null
  const s = raw.trim().toLowerCase()
  if (!s || s === 'none' || s === 'transparent' || s === 'inherit' || s === 'currentcolor') return null
  if (s === 'white') return { r: 255, g: 255, b: 255 }
  if (s === 'black') return { r: 0, g: 0, b: 0 }
  const rgb = s.match(/^rgba?\(\s*([\d.]+)(%?)\s*,\s*([\d.]+)(%?)\s*,\s*([\d.]+)(%?)/)
  if (rgb) {
    const c = (val: string, pct: string) =>
      Math.max(0, Math.min(255, Math.round(pct ? (parseFloat(val) * 255) / 100 : parseFloat(val))))
    return { r: c(rgb[1], rgb[2]), g: c(rgb[3], rgb[4]), b: c(rgb[5], rgb[6]) }
  }
  const hex = s.match(/^#([0-9a-f]{3}|[0-9a-f]{6})$/)
  if (hex) {
    const h = hex[1]
    if (h.length === 3) {
      return {
        r: parseInt(h[0] + h[0], 16),
        g: parseInt(h[1] + h[1], 16),
        b: parseInt(h[2] + h[2], 16),
      }
    }
    return {
      r: parseInt(h.slice(0, 2), 16),
      g: parseInt(h.slice(2, 4), 16),
      b: parseInt(h.slice(4, 6), 16),
    }
  }
  return null
}

function toHex(r: number, g: number, b: number): string {
  const c = (v: number) => Math.max(0, Math.min(255, Math.round(v))).toString(16).padStart(2, '0')
  return `#${c(r)}${c(g)}${c(b)}`
}

/** Map an FLTK light-surface RGB color into the dark Studio theme without hue-rotating curves. */
function mapDarkColor(rgb: Rgb, role: 'fill' | 'stroke', tag: string, isAxis: boolean): string {
  const { r, g, b } = rgb
  const max = Math.max(r, g, b)
  const min = Math.min(r, g, b)
  const sat = max - min
  const lum = 0.299 * r + 0.587 * g + 0.114 * b

  // Neutral grayscale tones (backgrounds, axes, gridlines, table fills, black text)
  if (sat <= 18) {
    // WebMirror.cpp sets AXIS_BACKGROUND = rgb(245,245,245); plots/tables clear with FL_WHITE (255,255,255)
    if (lum >= 240) {
      if (role === 'fill' && (tag === 'rect' || tag === 'polygon' || tag === 'path')) {
        if (isAxis || (r <= 249 && g <= 249 && b <= 249)) return AXIS_BG
        return CANVAS_BG
      }
      if (role === 'stroke') return isAxis ? AXIS_BG : CANVAS_BG
      return INK_LIGHT
    }
    if (lum >= 180) {
      if (role === 'fill' && tag === 'rect') return TABLE_HEADER_BG
      return GRID_STROKE
    }
    if (lum >= 105) {
      return role === 'stroke' ? '#4b5563' : INK_MUTED
    }
    // Dark gray / black ink (axes, tick labels, text, black curves)
    return INK_LIGHT
  }

  // Saturated engineering curve / marker colors: preserve hue, lift dark colors (e.g. pure blue) for dark bg
  if (lum < 115) {
    const scale = 175 / Math.max(1, max)
    const lift = 48
    return toHex(r * scale + lift, g * scale + lift, b * scale + lift)
  }
  return toHex(r, g, b)
}

function remapStyleString(style: string, tag: string, isAxis: boolean): string {
  return style
    .split(';')
    .map((decl) => {
      const idx = decl.indexOf(':')
      if (idx < 0) return decl
      const prop = decl.slice(0, idx).trim().toLowerCase()
      const val = decl.slice(idx + 1).trim()
      if (prop === 'fill' || prop === 'stroke') {
        const rgb = parseColor(val)
        if (rgb) return `${prop}:${mapDarkColor(rgb, prop, tag, isAxis)}`
      }
      return decl
    })
    .join(';')
}

/**
 * Parse and dark-theme raw SVG emitted by OpenVSP's `Fl_SVG_File_Surface`.
 * Strips active elements (`<script>`, `<foreignObject>`, `on*` handlers) for safety.
 */
export function themeInlineSvg(
  rawSvg: string,
  isAxis: boolean,
  translateText?: (raw: string) => string,
): string {
  if (!rawSvg) return ''
  try {
    const doc = new DOMParser().parseFromString(rawSvg, 'image/svg+xml')
    const svg = doc.documentElement
    if (!svg || svg.tagName.toLowerCase() !== 'svg' || doc.querySelector('parsererror')) {
      return ''
    }

    // Ensure crisp vector scaling inside container bounds
    const rawW = parseFloat(svg.getAttribute('width') || '0')
    const rawH = parseFloat(svg.getAttribute('height') || '0')
    if (!svg.getAttribute('viewBox') && rawW > 0 && rawH > 0) {
      svg.setAttribute('viewBox', `0 0 ${rawW} ${rawH}`)
    }
    svg.setAttribute('width', '100%')
    svg.setAttribute('height', '100%')
    if (!svg.getAttribute('preserveAspectRatio')) {
      svg.setAttribute('preserveAspectRatio', 'none')
    }

    const nodes = Array.from(svg.querySelectorAll('*'))
    for (const el of nodes) {
      const tag = el.tagName.toLowerCase()
      if (tag === 'script' || tag === 'foreignobject') {
        el.remove()
        continue
      }
      for (const attr of Array.from(el.attributes)) {
        const name = attr.name.toLowerCase()
        if (name.startsWith('on')) {
          el.removeAttribute(attr.name)
        } else if (
          (name === 'href' || name === 'xlink:href') &&
          /^\s*(?:(?:javascript|vbscript):|data:\s*text\/html)/i.test(attr.value)
        ) {
          el.removeAttribute(attr.name)
        }
      }
      const fillAttr = el.getAttribute('fill')
      const fillRgb = parseColor(fillAttr)
      if (fillRgb) {
        el.setAttribute('fill', mapDarkColor(fillRgb, 'fill', tag, isAxis))
      }
      const strokeAttr = el.getAttribute('stroke')
      const strokeRgb = parseColor(strokeAttr)
      if (strokeRgb) {
        el.setAttribute('stroke', mapDarkColor(strokeRgb, 'stroke', tag, isAxis))
      }
      const styleAttr = el.getAttribute('style')
      if (styleAttr) {
        el.setAttribute('style', remapStyleString(styleAttr, tag, isAxis))
      }
      if (translateText && (tag === 'text' || tag === 'tspan')) {
        for (const child of Array.from(el.childNodes)) {
          if (child.nodeType === Node.TEXT_NODE && child.nodeValue) {
            const rawText = child.nodeValue
            if (/[A-Za-z]/.test(rawText) && !/^[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$/.test(rawText.trim())) {
              const nextText = translateText(rawText)
              if (nextText && nextText !== rawText) {
                child.nodeValue = nextText
              }
            }
          }
        }
      }
    }

    return new XMLSerializer().serializeToString(svg)
  } catch {
    return ''
  }
}
