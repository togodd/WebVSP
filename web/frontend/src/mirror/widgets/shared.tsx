import { type CSSProperties, type ReactNode } from 'react'
import { displayLabel } from '../../i18n'
import { parseSymbol } from '../../lib/fltkLabel'
import { ALIGN, boxStyle, isGray } from '../fltk'
import type { MWidget } from '../types'
import { fontStyle } from './widgetUtils'

/** Label drawn outside a widget per its FLTK align bits (inputs, sliders, choices, groups). */
export function OutsideLabel({ w }: { w: MWidget }) {
  const text = displayLabel(w.label)
  if (!text) return null
  const a = w.align
  const fs = fontStyle(w)
  const style: CSSProperties = { position: 'absolute', whiteSpace: 'nowrap', color: 'var(--fg-1)', ...fs, lineHeight: '1.2' }
  if (a & ALIGN.TOP) {
    Object.assign(style, { bottom: '100%', left: a & ALIGN.LEFT ? 0 : undefined, right: a & ALIGN.RIGHT ? 0 : undefined })
    if (!(a & (ALIGN.LEFT | ALIGN.RIGHT))) Object.assign(style, { left: '50%', transform: 'translateX(-50%)' })
  } else if (a & ALIGN.BOTTOM) {
    Object.assign(style, { top: '100%', left: a & ALIGN.LEFT ? 0 : undefined, right: a & ALIGN.RIGHT ? 0 : undefined })
    if (!(a & (ALIGN.LEFT | ALIGN.RIGHT))) Object.assign(style, { left: '50%', transform: 'translateX(-50%)' })
  } else if (a & ALIGN.RIGHT) {
    Object.assign(style, { left: '100%', top: '50%', transform: 'translateY(-50%)', paddingLeft: 3 })
  } else {
    Object.assign(style, { right: '100%', top: '50%', transform: 'translateY(-50%)', paddingRight: 3 })
  }
  return <span style={style}>{text}</span>
}

/** A label's content: text, or an FLTK symbol drawn rotated/flipped like FLTK does. */
export function LabelContent({ label }: { label?: string }) {
  const sym = parseSymbol(label)
  if (!sym) return <>{displayLabel(label)}</>
  const scale = `${sym.flipX ? -1 : 1}, ${sym.flipY ? -1 : 1}`
  return (
    <span className="m-sym" style={{ transform: `rotate(${sym.rotate}deg) scale(${scale})` }}>
      {sym.glyph}
    </span>
  )
}

/** Inline label for widgets that draw their label inside (buttons, boxes). */
export function InnerLabel({ w, children }: { w: MWidget; children?: ReactNode }) {
  const a = w.align
  const justify = a & ALIGN.LEFT ? 'flex-start' : a & ALIGN.RIGHT ? 'flex-end' : 'center'
  const alignItems = a & ALIGN.TOP ? 'flex-start' : a & ALIGN.BOTTOM ? 'flex-end' : 'center'
  return (
    <span
      className="m-inner"
      style={{ justifyContent: justify, alignItems, whiteSpace: a & ALIGN.WRAP ? 'normal' : 'nowrap', ...fontStyle(w) }}
    >
      {children ?? <LabelContent label={w.label} />}
    </span>
  )
}

export function BoxFill({ w }: { w: MWidget }) {
  const kind = boxStyle(w.box)
  if (kind === 'none') return null
  // Unlabelled colored boxes show data (a geom's color, a swatch); labelled ones are
  // section headers and take the gray theme.
  const swatch = !w.label && !isGray(w.col)
  const header = !!w.label && !isGray(w.col)
  return (
    <div
      className={'m-box m-box-' + kind + (header ? ' m-box-header' : '')}
      style={swatch ? { background: w.col, borderColor: 'transparent' } : undefined}
    />
  )
}
