import { useEffect } from 'react'
import { api } from '../api/client'
import { dispatchGeomAction, geomCommandsAvailable, isTextOrUtility } from '../mirror/geomBrowserActions'
import { useMirror } from '../mirror/store'
import { useStore } from '../store'
import { useViewer } from '../viewer/store'
import { applyTransform, cancelTransform, setTransformAxis, startTransform, typeTransform, useTransform } from '../viewport/transformStore'
import { useLayoutStore } from './layoutStore'

/**
 * Switchable CAD / OpenVSP / Blender keyboard bindings:
 *   - 'studio' (default CAD-safe): preserves native OpenVSP `r` (Set Rotation Center) and `x`
 *     (View Front Of); uses `Shift+G` / `Shift+R` for modal move/rotate, `Delete` to delete,
 *     and keeps `A/Alt+A`, `H/Shift+H/Alt+H`, `Z/Shift+Z`, `Shift+D`.
 *   - 'openvsp' (Classic): disables all bare single-letter Blender bindings so native OpenVSP
 *     shortcuts pass through untouched (`Delete` and Ctrl+C/X/V/A in Geom Browser remain).
 *   - 'blender': full Blender keys (`G/R/X/A/H/Z/Shift+D`).
 *
 * Also fixes the 600ms global click-swallowing race by swallowing ONLY the completing mouse/click
 * sequence of the confirming/cancelling pointer press (cleared immediately on next pointerdown).
 */
export function useBlenderKeys() {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (isImportNotice(e)) {
        if (!viewKeysFree()) blockNotice(e)
        else if (e.key !== 'Enter' && e.key !== ' ') e.stopImmediatePropagation()
        return
      }
      if (useTransform.getState().mode) return transformKey(e)
      if (isTextOrUtility(e.target) || (e.target instanceof Element && e.target.closest('[data-geom-menu]'))) return
      if (e.repeat || !geomCommandsAvailable()) return
      if (e.ctrlKey || e.metaKey) {
        if (e.altKey || e.shiftKey || !(e.target instanceof Element && e.target.closest('.geom-tree'))) return
        const action = ({ c: 'copy', x: 'cut', v: 'paste', a: 'all' } as const)[e.key.toLowerCase() as 'c' | 'x' | 'v' | 'a']
        if (!action) return
        e.preventDefault()
        e.stopPropagation()
        dispatchGeomAction(action)
        return
      }
      if (e.key === 'Delete' && !e.altKey && !e.shiftKey) {
        e.preventDefault()
        e.stopPropagation()
        return dispatchGeomAction('delete')
      }

      const keymap = useLayoutStore.getState().keymap
      if (keymap === 'openvsp') return

      // e.code: with Alt (Option on a Mac) e.key is another character.
      const key = { KeyA: 'a', KeyH: 'h', KeyZ: 'z', KeyG: 'g', KeyR: 'r', KeyD: 'd', KeyX: 'x' }[e.code]
      if (!key) return
      let action: (() => unknown) | null = null
      if (key === 'a') action = e.shiftKey ? null : e.altKey ? () => api.pick('') : () => dispatchGeomAction('all')
      else if (key === 'h') action = e.altKey && e.shiftKey ? null : () => dispatchGeomAction(e.altKey ? 'showAll' : e.shiftKey ? 'only' : 'hide')
      else if (key === 'z') action = e.altKey ? null : () => toggleWire(!e.shiftKey)
      else if (key === 'd') action = e.shiftKey && !e.altKey ? () => dispatchGeomAction('duplicate') : null
      else if (key === 'x') {
        // In 'studio' scheme, plain X is left free for native OpenVSP "View Front Of".
        action = keymap === 'blender' && !e.shiftKey && !e.altKey ? () => dispatchGeomAction('delete') : null
      } else if (key === 'g' || key === 'r') {
        if (keymap === 'blender') {
          action = !e.altKey && !e.shiftKey ? () => startTransform(key === 'g' ? 'move' : 'rotate') : null
        } else {
          // In 'studio' scheme, plain R stays free for native OpenVSP "Set Rotation Center";
          // Shift+G / Shift+R invoke modal move/rotate cleanly.
          action = !e.altKey && e.shiftKey ? () => startTransform(key === 'g' ? 'move' : 'rotate') : null
        }
      }
      if (!action) return
      e.preventDefault()
      e.stopPropagation()
      void action()
    }

    // While G / R runs, a click applies it and a right click cancels; neither reaches the view.
    // Swallow ONLY the tail events (pointerup/mouseup/click/contextmenu) of that single gesture —
    // never block a subsequent user pointerdown/click!
    const onPointer = (e: PointerEvent) => {
      if (isImportNotice(e)) {
        if (!viewKeysFree()) blockNotice(e)
        return
      }
      // A fresh pointerdown always clears any pending tail-swallow from a prior finished transform.
      if (!useTransform.getState().mode) {
        swallowGesture = null
        return
      }
      if (e.button !== 0 && e.button !== 2) return
      e.preventDefault()
      e.stopPropagation()
      if (e.button === 0) applyTransform()
      else cancelTransform()
      swallowGesture = {
        pointerId: e.pointerId,
        button: e.button,
        expiresAt: performance.now() + 250,
      }
    }

    const swallow = (e: Event) => {
      if (isImportNotice(e)) {
        if (!viewKeysFree()) blockNotice(e)
        return
      }
      if (useTransform.getState().mode) {
        e.preventDefault()
        e.stopPropagation()
        return
      }
      if (!swallowGesture) return
      if (performance.now() > swallowGesture.expiresAt) {
        swallowGesture = null
        return
      }
      if ('pointerId' in e && typeof (e as PointerEvent).pointerId === 'number') {
        if ((e as PointerEvent).pointerId !== swallowGesture.pointerId) return
      }
      e.preventDefault()
      e.stopPropagation()
      // End the swallow right after the matching click or contextmenu fires
      if (e.type === 'click' || e.type === 'contextmenu') {
        swallowGesture = null
      }
    }

    const isolateNoticeKey = (e: Event) => { if (isImportNotice(e)) e.stopPropagation() }
    const onNoticeKeyUp = (e: KeyboardEvent) => {
      if (!isImportNotice(e)) return
      if (!viewKeysFree()) blockNotice(e)
      else if (e.key !== 'Enter' && e.key !== ' ') e.stopImmediatePropagation()
    }
    window.addEventListener('keyup', onNoticeKeyUp, true)
    document.addEventListener('keydown', isolateNoticeKey)
    document.addEventListener('keyup', isolateNoticeKey)
    window.addEventListener('keydown', onKey, true)
    window.addEventListener('pointerdown', onPointer, true)
    for (const type of ['pointerup', 'click', 'contextmenu', 'mousedown', 'mouseup']) window.addEventListener(type, swallow, true)
    return () => {
      window.removeEventListener('keyup', onNoticeKeyUp, true)
      document.removeEventListener('keydown', isolateNoticeKey)
      document.removeEventListener('keyup', isolateNoticeKey)
      window.removeEventListener('keydown', onKey, true)
      window.removeEventListener('pointerdown', onPointer, true)
      for (const type of ['pointerup', 'click', 'contextmenu', 'mousedown', 'mouseup']) window.removeEventListener(type, swallow, true)
    }
  }, [])
}

let swallowGesture: { pointerId: number; button: number; expiresAt: number } | null = null

/** The 3D view's keys are free: no prompt open and the results viewer (which covers it) shut. */
const viewKeysFree = () => !useMirror.getState().dialogs.length && !document.querySelector('.modal-backdrop, .studio-modal-backdrop, .cmd-backdrop') && !useViewer.getState().open

// Notices may be dismissed during a transform, but never through a modal or the viewer.
const isImportNotice = (e: Event) => e.target instanceof Element && !!e.target.closest('[data-partial-import-notice]')
const blockNotice = (e: Event) => { e.preventDefault(); e.stopImmediatePropagation() }

/** A key while G / R runs: X / Y / Z hold an axis, digits type the value, Enter applies, Esc
 *  cancels, G / R switch to the other. Every other key is kept from the page meanwhile. */
function transformKey(e: KeyboardEvent) {
  if (['Shift', 'Control', 'Alt', 'Meta'].includes(e.key)) return
  e.preventDefault()
  e.stopPropagation()
  const k = e.key
  if (k === 'Escape') cancelTransform()
  else if (k === 'Enter') applyTransform()
  else if (/^[xyz]$/i.test(k) && !e.ctrlKey) setTransformAxis('xyz'.indexOf(k.toLowerCase()))
  else if (/^[0-9.-]$/.test(k) || k === 'Backspace') typeTransform(k)
  else if (/^[gr]$/i.test(k) && !e.repeat) {
    const mode = k.toLowerCase() === 'g' ? 'move' : 'rotate'
    if (useTransform.getState().mode !== mode) {
      cancelTransform()
      void startTransform(mode)
    }
  }
}

const WIRE = 0
const SHADE = 2
const NONE = 4

/** Z (the selection) and Shift+Z (every geom): wireframe, or shaded when they're all wireframe
 *  already. Shift+Z judges by the shown geoms. Geoms drawn as None stay that way. */
async function toggleWire(selected: boolean) {
  const tree = useStore.getState().tree
  if (!tree) return
  const active = new Set(tree.active)
  const geoms = tree.geoms.filter((g) => g.drawType !== NONE && (selected ? active.has(g.id) : true))
  const judged = selected ? geoms : geoms.filter((g) => g.shown)
  if (!geoms.length) return
  const allWire = (judged.length ? judged : geoms).every((g) => g.drawType === WIRE)
  await api.setDrawType(geoms.map((g) => g.id), allWire ? SHADE : WIRE)
}
