/** Pure Three.js BufferGeometry builders, colorbar ramp, and ref-counted cache for VSPAERO `.adb` fields. */
import * as THREE from 'three'
import type { AdbCase, AdbFile } from '../../viewer/adb'
import type { AdbQuantity } from '../../viewer/store'

const RAMP: ReadonlyArray<[number, number, number]> = [
  [0, 0, 1], // blue
  [0, 1, 1], // cyan
  [0, 1, 0], // green
  [1, 1, 0], // yellow
  [1, 0, 0], // red
  [1, 0, 1], // magenta
]

const WAKE_FADE_LENGTH = 1
const WAKE_FADE_STEPS = 12
const WAKE_COLOR = new THREE.Color('#5aa9ff')

function rampColor(per: number, out: Float32Array, o: number) {
  const clamped = Math.max(0, Math.min(1, per))
  const scaled = clamped * (RAMP.length - 1)
  const i = Math.min(RAMP.length - 2, Math.floor(scaled))
  const f = scaled - i
  const a = RAMP[i]
  const b = RAMP[i + 1]
  out[o] = a[0] + (b[0] - a[0]) * f
  out[o + 1] = a[1] + (b[1] - a[1]) * f
  out[o + 2] = a[2] + (b[2] - a[2]) * f
}

export const RAMP_CSS = (() => {
  const stops: string[] = []
  const tmp = new Float32Array(3)
  for (let i = 0; i <= 10; i++) {
    rampColor(i / 10, tmp, 0)
    stops.push(`rgb(${Math.round(tmp[0] * 255)},${Math.round(tmp[1] * 255)},${Math.round(tmp[2] * 255)}) ${i * 10}%`)
  }
  return `linear-gradient(90deg, ${stops.join(', ')})`
})()

function fieldValues(c: AdbCase, q: AdbQuantity): Float32Array | null {
  if (q === 'shaded') return null
  if (q === 'cp') return c.cp
  if (q === 'cpUnsteady') return c.cpUnsteady
  if (q === 'gamma') return c.gamma
  const out = new Float32Array(c.cp.length)
  for (let i = 0; i < c.cp.length; i++) out[i] = c.cp[i] - (c.cpUnsteady[i] ?? 0)
  return out
}

function visibleTriangles(c: AdbCase, caseIdx: number, wakeSurfaces: boolean): number[] {
  const out: number[] = []
  for (let i = 0; i < c.surfaceId.length; i++) {
    if (c.surfaceId[i] > 0 || (wakeSurfaces && c.minValidStep[i] <= caseIdx)) {
      out.push(i)
    }
  }
  return out
}

export interface FieldStats {
  lo: number
  hi: number
  auto: [number, number]
}

function computeFieldStats(
  vals: Float32Array | null,
  visible: number[],
  panelSubsonicCp: boolean,
  cpMax: number,
): FieldStats {
  if (!vals || !visible.length) return { lo: 0, hi: 1, auto: [0, 1] }
  let lo = Infinity
  let hi = -Infinity
  let sum = 0
  let sum2 = 0
  let count = 0
  for (const idx of visible) {
    const v = vals[idx]
    if (!Number.isFinite(v)) continue
    if (v < lo) lo = v
    if (v > hi) hi = v
    sum += v
    sum2 += v * v
    count++
  }
  if (!count) return { lo: 0, hi: 1, auto: [0, 1] }
  if (panelSubsonicCp) {
    const hiClip = Math.min(hi, Number.isFinite(cpMax) ? cpMax : hi)
    return { lo, hi, auto: [-1.5, hiClip > -1.5 ? hiClip : -0.5] }
  }
  const mean = sum / count
  const sd = Math.sqrt(Math.max(0, sum2 / count - mean * mean))
  const min = Math.max(lo, mean - sd)
  const max = Math.min(hi, mean + sd)
  const auto: [number, number] = max > min ? [min, max] : [lo, hi > lo ? hi : lo + 1]
  return { lo, hi, auto }
}

function computeModelBox(c: AdbCase): THREE.Box3 | null {
  const box = new THREE.Box3()
  const v = new THREE.Vector3()
  let any = false
  for (let i = 0; i < c.surfaceId.length; i++) {
    if (c.surfaceId[i] <= 0) continue
    for (let k = 0; k < 3; k++) {
      const vi = c.tris[i * 3 + k] * 3
      const x = c.nodes[vi]
      const y = c.nodes[vi + 1]
      const z = c.nodes[vi + 2]
      if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(z)) continue
      v.set(x, y, z)
      box.expandByPoint(v)
      any = true
    }
  }
  return any ? box : null
}

function buildSurfaceGeometry(
  c: AdbCase,
  visible: number[],
  vals: Float32Array | null,
  range: [number, number],
  smooth: boolean,
): THREE.BufferGeometry {
  const geo = new THREE.BufferGeometry()
  const [min, max] = range
  const span = max - min || 1

  if (smooth) {
    const nNodes = Math.floor(c.nodes.length / 3)
    const idx = new Uint32Array(visible.length * 3)
    const col = new Float32Array(nNodes * 3)
    if (vals) {
      const acc = new Float64Array(nNodes)
      const wt = new Float64Array(nNodes)
      for (let i = 0; i < visible.length; i++) {
        const ti = visible[i]
        const w = Math.max(1e-12, c.area[ti] || 1)
        const v = vals[ti] ?? 0
        const a = c.tris[ti * 3]
        const b = c.tris[ti * 3 + 1]
        const d = c.tris[ti * 3 + 2]
        idx[i * 3] = a
        idx[i * 3 + 1] = b
        idx[i * 3 + 2] = d
        if (Number.isFinite(v)) {
          acc[a] += v * w
          wt[a] += w
          acc[b] += v * w
          wt[b] += w
          acc[d] += v * w
          wt[d] += w
        }
      }
      for (let n = 0; n < nNodes; n++) {
        if (wt[n] > 0) {
          rampColor((acc[n] / wt[n] - min) / span, col, n * 3)
        } else {
          col[n * 3] = 0.85
          col[n * 3 + 1] = 0.85
          col[n * 3 + 2] = 0.85
        }
      }
    } else {
      for (let i = 0; i < visible.length; i++) {
        const ti = visible[i]
        idx[i * 3] = c.tris[ti * 3]
        idx[i * 3 + 1] = c.tris[ti * 3 + 1]
        idx[i * 3 + 2] = c.tris[ti * 3 + 2]
      }
      col.fill(0.85)
    }
    geo.setAttribute('position', new THREE.BufferAttribute(c.nodes, 3))
    geo.setAttribute('color', new THREE.BufferAttribute(col, 3))
    geo.setIndex(new THREE.BufferAttribute(idx, 1))
    geo.computeVertexNormals()
    return geo
  }

  const pos = new Float32Array(visible.length * 9)
  const col = new Float32Array(visible.length * 9)
  const tmp = new Float32Array(3)
  for (let i = 0; i < visible.length; i++) {
    const ti = visible[i]
    if (vals && Number.isFinite(vals[ti])) {
      rampColor((vals[ti] - min) / span, tmp, 0)
    } else {
      tmp[0] = 0.85
      tmp[1] = 0.85
      tmp[2] = 0.85
    }
    for (let k = 0; k < 3; k++) {
      const vi = c.tris[ti * 3 + k] * 3
      const dst = i * 9 + k * 3
      pos[dst] = c.nodes[vi] ?? 0
      pos[dst + 1] = c.nodes[vi + 1] ?? 0
      pos[dst + 2] = c.nodes[vi + 2] ?? 0
      col[dst] = tmp[0]
      col[dst + 1] = tmp[1]
      col[dst + 2] = tmp[2]
    }
  }
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3))
  geo.setAttribute('color', new THREE.BufferAttribute(col, 3))
  geo.computeVertexNormals()
  return geo
}

function buildWireframe(c: AdbCase, visible: number[]): THREE.BufferGeometry {
  const pos = new Float32Array(visible.length * 18)
  for (let i = 0; i < visible.length; i++) {
    const ti = visible[i]
    const a = c.tris[ti * 3] * 3
    const b = c.tris[ti * 3 + 1] * 3
    const d = c.tris[ti * 3 + 2] * 3
    const o = i * 18
    pos[o] = c.nodes[a]; pos[o + 1] = c.nodes[a + 1]; pos[o + 2] = c.nodes[a + 2]
    pos[o + 3] = c.nodes[b]; pos[o + 4] = c.nodes[b + 1]; pos[o + 5] = c.nodes[b + 2]
    pos[o + 6] = c.nodes[b]; pos[o + 7] = c.nodes[b + 1]; pos[o + 8] = c.nodes[b + 2]
    pos[o + 9] = c.nodes[d]; pos[o + 10] = c.nodes[d + 1]; pos[o + 11] = c.nodes[d + 2]
    pos[o + 12] = c.nodes[d]; pos[o + 13] = c.nodes[d + 1]; pos[o + 14] = c.nodes[d + 2]
    pos[o + 15] = c.nodes[a]; pos[o + 16] = c.nodes[a + 1]; pos[o + 17] = c.nodes[a + 2]
  }
  const geo = new THREE.BufferGeometry()
  geo.setAttribute('position', new THREE.BufferAttribute(pos, 3))
  return geo
}

function buildWakes(c: AdbCase, steady: boolean): THREE.BufferGeometry | null {
  if (!c.trails.length) return null
  const positions: number[] = []
  const colors: number[] = []
  const r = WAKE_COLOR.r
  const g = WAKE_COLOR.g
  const b = WAKE_COLOR.b
  const fade = (u: number) => 1 - u * u * (3 - 2 * u)

  for (const tr of c.trails) {
    const rawN = Math.floor(tr.points.length / 3)
    const n = rawN - (steady && rawN > 2 ? 1 : 0)
    if (n < 2) continue
    let length = 0
    for (let j = 0; j < n - 1; j++) {
      const ax = tr.points[j * 3], ay = tr.points[j * 3 + 1], az = tr.points[j * 3 + 2]
      const bx = tr.points[(j + 1) * 3], by = tr.points[(j + 1) * 3 + 1], bz = tr.points[(j + 1) * 3 + 2]
      positions.push(ax, ay, az, bx, by, bz)
      colors.push(r, g, b, 1, r, g, b, 1)
      length += Math.hypot(bx - ax, by - ay, bz - az)
    }
    if (length > 1e-6) {
      const p0x = tr.points[(n - 2) * 3], p0y = tr.points[(n - 2) * 3 + 1], p0z = tr.points[(n - 2) * 3 + 2]
      const p1x = tr.points[(n - 1) * 3], p1y = tr.points[(n - 1) * 3 + 1], p1z = tr.points[(n - 1) * 3 + 2]
      const dx = p1x - p0x, dy = p1y - p0y, dz = p1z - p0z
      const dlen = Math.hypot(dx, dy, dz)
      if (dlen > 1e-9) {
        const ux = dx / dlen, uy = dy / dlen, uz = dz / dlen
        const ext = length * WAKE_FADE_LENGTH
        for (let s = 0; s < WAKE_FADE_STEPS; s++) {
          const t0 = s / WAKE_FADE_STEPS
          const t1 = (s + 1) / WAKE_FADE_STEPS
          positions.push(
            p1x + ux * ext * t0, p1y + uy * ext * t0, p1z + uz * ext * t0,
            p1x + ux * ext * t1, p1y + uy * ext * t1, p1z + uz * ext * t1,
          )
          const a0 = fade(t0)
          const a1 = fade(t1)
          colors.push(r, g, b, a0, r, g, b, a1)
        }
      }
    }
  }
  if (!positions.length) return null
  const geo = new THREE.BufferGeometry()
  geo.setAttribute('position', new THREE.Float32BufferAttribute(positions, 3))
  geo.setAttribute('color', new THREE.Float32BufferAttribute(colors, 4))
  return geo
}

export function getEffectiveRange(
  adb: AdbFile,
  c: AdbCase,
  caseIndex: number,
  quantity: AdbQuantity,
  wakeSurfaces: boolean,
  manualRange: [number, number] | null,
): { visible: number[]; vals: Float32Array | null; stats: FieldStats; range: [number, number] } {
  const visible = visibleTriangles(c, caseIndex, wakeSurfaces)
  const vals = fieldValues(c, quantity)
  const panelSubsonicCp = adb.header.modelType === 2 && c.mach < 1 && (quantity === 'cp' || quantity === 'cpSteady')
  const stats = computeFieldStats(vals, visible, panelSubsonicCp, c.cpMax)
  const range: [number, number] =
    manualRange && Number.isFinite(manualRange[0]) && Number.isFinite(manualRange[1]) && manualRange[1] > manualRange[0]
      ? manualRange
      : stats.auto
  return { visible, vals, stats, range }
}

export interface SharedCpGeometry {
  surfaceGeo: THREE.BufferGeometry
  wireGeo: THREE.BufferGeometry | null
  wakeGeo: THREE.BufferGeometry | null
  size: number
  cg: [number, number, number]
}

export interface CpGeoCacheEntry {
  key: string
  adb: AdbFile
  built: SharedCpGeometry
  refs: number
}

const cpGeoCache = new Map<string, CpGeoCacheEntry>()

export function cpCacheKey(
  caseIndex: number,
  quantity: AdbQuantity,
  smooth: boolean,
  wireframe: boolean,
  wakes: boolean,
  wakeSurfaces: boolean,
  manualRange: [number, number] | null,
): string {
  const mr = manualRange ? `${manualRange[0]}:${manualRange[1]}` : 'auto'
  return `${caseIndex}|${quantity}|${smooth ? 1 : 0}|${wireframe ? 1 : 0}|${wakes ? 1 : 0}|${wakeSurfaces ? 1 : 0}|${mr}`
}

function acquireCpGeometry(
  adb: AdbFile,
  key: string,
  caseIndex: number,
  quantity: AdbQuantity,
  smooth: boolean,
  wireframe: boolean,
  wakes: boolean,
  wakeSurfaces: boolean,
  manualRange: [number, number] | null,
): CpGeoCacheEntry | null {
  const existing = cpGeoCache.get(key)
  if (existing && existing.adb === adb) {
    existing.refs++
    return existing
  }
  try {
    const c = adb.getCase(caseIndex)
    const { visible, vals, range } = getEffectiveRange(adb, c, caseIndex, quantity, wakeSurfaces, manualRange)
    if (!visible.length) return null
    const surfaceGeo = buildSurfaceGeometry(c, visible, vals, range, smooth)
    const wireGeo = wireframe ? buildWireframe(c, visible) : null
    const wakeGeo = wakes ? buildWakes(c, !adb.header.timeAccurate) : null
    const box = computeModelBox(c)
    const size = box ? Math.max(0.5, box.getSize(new THREE.Vector3()).length()) : 10
    const entry: CpGeoCacheEntry = {
      key,
      adb,
      built: { surfaceGeo, wireGeo, wakeGeo, size, cg: adb.header.cg },
      refs: 1,
    }
    cpGeoCache.set(key, entry)
    return entry
  } catch {
    return null
  }
}

function releaseCpGeometry(entry: CpGeoCacheEntry | null) {
  if (!entry) return
  entry.refs--
  if (entry.refs <= 0) {
    if (cpGeoCache.get(entry.key) === entry) cpGeoCache.delete(entry.key)
    entry.built.surfaceGeo.dispose()
    entry.built.wireGeo?.dispose()
    entry.built.wakeGeo?.dispose()
  }
}

export function getCpGeometrySnapshot(adb: AdbFile | null, key: string): SharedCpGeometry | null {
  if (!adb || !key) return null
  const entry = cpGeoCache.get(key)
  return entry && entry.adb === adb ? entry.built : null
}

/**
 * External-store subscription managing ref-counted GPU BufferGeometry lifetime strictly on
 * mount/unmount (never during render), preventing render-phase GPU leaks and disposal races.
 */
export function subscribeCpGeometry(
  adb: AdbFile,
  key: string,
  caseIndex: number,
  quantity: AdbQuantity,
  smooth: boolean,
  wireframe: boolean,
  wakes: boolean,
  wakeSurfaces: boolean,
  manualRange: [number, number] | null,
  onStoreChange: () => void,
): () => void {
  const entry = acquireCpGeometry(
    adb,
    key,
    caseIndex,
    quantity,
    smooth,
    wireframe,
    wakes,
    wakeSurfaces,
    manualRange,
  )
  onStoreChange()
  return () => {
    releaseCpGeometry(entry)
  }
}
