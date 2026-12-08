import { useRef, type CSSProperties } from 'react'
import { displayMessage } from '../../i18n'
import { ALIGN } from '../fltk'
import { childKey, sendMirror, useMirror } from '../store'
import type { MWidget } from '../types'

export const NO_CHILDREN: number[] = []

export function useChildren(win: number, parent: number) {
  return useMirror((s) => s.children[childKey(win, parent)] ?? NO_CHILDREN)
}

/** Sends values with at most one request in flight per widget, keeping only the newest. */
export function useThrottledSet(id: number) {
  const pending = useRef<string | null>(null)
  const timer = useRef<number | null>(null)
  return (v: string) => {
    pending.current = v
    if (timer.current !== null) return
    sendMirror({ op: 'set', id, v })
    pending.current = null
    timer.current = window.setTimeout(function flush() {
      timer.current = null
      if (pending.current !== null) {
        const p = pending.current
        pending.current = null
        sendMirror({ op: 'set', id, v: p })
        timer.current = window.setTimeout(flush, 40)
      }
    }, 40)
  }
}

export function fontStyle(w: MWidget): CSSProperties {
  return {
    fontSize: Math.max(9, w.ls || 12),
    fontWeight: w.lf % 2 === 1 ? 600 : 400,
    fontStyle: w.lf % 4 >= 2 ? 'italic' : undefined,
  }
}

export function tipOf(w: MWidget) {
  const parts = [w.tip, w.desc, w.parm].filter(Boolean) as string[]
  if (!parts.length) return undefined
  // Single-word tips (parm names) translate; sentences fall back to English.
  return parts.map((p) => displayMessage(p)).join('\n')
}

export function insideLabel(w: MWidget) {
  return (w.align & ALIGN.INSIDE) !== 0 || (w.align & 15) === 0
}
