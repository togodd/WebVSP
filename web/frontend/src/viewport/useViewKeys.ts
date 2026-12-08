import { useEffect } from 'react'
import type { ViewName } from '../store'

/**
 * Blender numpad navigation (top-row digits work too). Ctrl flips 1/3/7 to rear/other side/bottom.
 * Home, numpad . and F fit the model.
 */
function viewForKey(e: KeyboardEvent): ViewName | 'ortho' | null {
  const m = /^(?:Digit|Numpad)(\d)$/.exec(e.code)
  const k = m ? m[1] : e.key
  const ctrl = e.ctrlKey || e.metaKey
  switch (k) {
    case '1': return ctrl ? 'rear' : 'front'
    case '3': return ctrl ? 'right' : 'left' // from port: the nose on the left, as in Blender
    case '7': return ctrl ? 'bottom' : 'top'
    case '5': return 'ortho'
    case '9': return 'flip'
    case '4': return 'orbit-left'
    case '6': return 'orbit-right'
    case '8': return 'orbit-up'
    case '2': return 'orbit-down'
  }
  if (e.code === 'NumpadDecimal' || e.key === 'Home') return 'fit'
  if ((e.key === 'f' || e.key === 'F') && !ctrl) return 'fit'
  return null
}

/** Navigation keys, while `active()` says this view has them. */
export function useViewKeys(onView: (v: ViewName) => void, onToggleOrtho: () => void, active: () => boolean) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null
      if (t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)) return
      if (e.altKey || !active()) return
      const v = viewForKey(e)
      if (!v) return
      e.preventDefault()
      if (v === 'ortho') onToggleOrtho()
      else onView(v)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onView, onToggleOrtho, active])
}
