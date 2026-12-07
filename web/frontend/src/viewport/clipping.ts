/**
 * OpenVSP ClippingMgr -> Three.js Plane[] conversion.
 * Matches `VspGlWindow::_setClipping` (src/gui_and_draw/MainGLWindow.cpp:2376-2416):
 *   index 0..5 = [X>, X<, Y>, Y<, Z>, Z<]
 *   even index (GT): keeps coord <= val  -> normal[axis] = -1, constant = +val
 *   odd  index (LT): keeps coord >= val  -> normal[axis] = +1, constant = -val
 */
import { useMemo } from 'react'
import * as THREE from 'three'
import { useMirror } from '../mirror/store'

export function buildClippingPlanes(clip?: [number, number][]): THREE.Plane[] {
  if (!clip || clip.length < 6) return []
  const planes: THREE.Plane[] = []
  for (let i = 0; i < 6; i++) {
    const entry = clip[i]
    if (!entry || !entry[0]) continue
    const val = Number(entry[1])
    if (!Number.isFinite(val)) continue
    const axis = Math.floor(i / 2)
    const isLt = i % 2 === 1
    const normal = new THREE.Vector3(
      axis === 0 ? (isLt ? 1 : -1) : 0,
      axis === 1 ? (isLt ? 1 : -1) : 0,
      axis === 2 ? (isLt ? 1 : -1) : 0,
    )
    const constant = isLt ? -val : val
    planes.push(new THREE.Plane(normal, constant))
  }
  return planes
}

export function useClippingPlanes(): THREE.Plane[] {
  const clip = useMirror((s) => s.viewState?.clip)
  return useMemo(() => buildClippingPlanes(clip), [clip])
}
