/**
 * Full 3D VSPAERO `.adb` Aerodynamic Field Overlay & HUD (Phase A M2 · B3):
 * Restores complete desktop VSPViewer / ResultsViewer post-processing fidelity inside
 * the unified Three.js viewport:
 *  - 5 field quantities (ΔCp/Cp, Steady Cp, Unsteady Cp, Vorticity γ, Shaded)
 *  - Area-weighted smooth nodal shading vs flat panel shading + mesh wireframe overlay
 *  - Unsteady wake-surface filtering (`surfaceId > 0`) & far-field smoothstep wake streamlines
 *  - Y-plane symmetry mirroring, CG sphere & coordinate axes
 *  - Subsonic panel outlier clipping `[-1.5, cpMax]`, 1σ auto-range, and manual Min/Max colorbar
 *  - Full 8+ aerodynamic coefficients (CLtot, CDo, CDi, CDtot, CStot, L/D, E, CMx, CMy, CMz),
 *    reference dimensions (Sref, Bref, Cref, CG), and `<` / `>` case stepping.
 */
import { useThree } from '@react-three/fiber'
import { useEffect, useMemo } from 'react'
import * as THREE from 'three'
import { Button } from '../../design-system/primitives'
import { t, useLocale } from '../../i18n'
import { polarRow, type AdbCase, type AdbFile } from '../../viewer/adb'
import { useViewer, type AdbQuantity } from '../../viewer/store'
import { useClippingPlanes } from '../../viewport/clipping'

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

const RAMP_CSS = (() => {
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

interface FieldStats {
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

function getEffectiveRange(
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

/** 3D Cp/Vorticity/Shaded mesh + wakes + wireframe + symmetry + CG/Axes inside the unified scene. */
export function CpFieldMesh() {
  const invalidate = useThree((s) => s.invalidate)
  const clippingPlanes = useClippingPlanes()
  const open = useViewer((s) => s.open)
  const adb = useViewer((s) => s.adb)
  const caseIndex = useViewer((s) => s.caseIndex)
  const quantity = useViewer((s) => s.quantity)
  const smooth = useViewer((s) => s.smooth)
  const wireframe = useViewer((s) => s.wireframe)
  const wakes = useViewer((s) => s.wakes)
  const wakeSurfaces = useViewer((s) => s.wakeSurfaces)
  const mirror = useViewer((s) => s.mirror)
  const showCG = useViewer((s) => s.showCG)
  const showAxes = useViewer((s) => s.showAxes)
  const manualRange = useViewer((s) => s.manualRange)

  const built = useMemo(() => {
    if (!open || !adb) return null
    try {
      const c = adb.getCase(caseIndex)
      const { visible, vals, range } = getEffectiveRange(adb, c, caseIndex, quantity, wakeSurfaces, manualRange)
      if (!visible.length) return null
      const surfaceGeo = buildSurfaceGeometry(c, visible, vals, range, smooth)
      const wireGeo = wireframe ? buildWireframe(c, visible) : null
      const wakeGeo = wakes ? buildWakes(c, !adb.header.timeAccurate) : null
      const box = computeModelBox(c)
      const size = box ? Math.max(0.5, box.getSize(new THREE.Vector3()).length()) : 10
      return { surfaceGeo, wireGeo, wakeGeo, size, cg: adb.header.cg }
    } catch {
      return null
    }
  }, [open, adb, caseIndex, quantity, smooth, wireframe, wakes, wakeSurfaces, manualRange])

  useEffect(() => {
    invalidate()
  }, [built, mirror, showCG, showAxes, clippingPlanes, invalidate])

  useEffect(() => () => {
    built?.surfaceGeo.dispose()
    built?.wireGeo?.dispose()
    built?.wakeGeo?.dispose()
  }, [built])

  if (!built) return null
  const copies = mirror ? [1, -1] : [1]

  return (
    <group renderOrder={3}>
      {copies.map((sy) => (
        <group key={sy} scale={[1, sy, 1]}>
          <mesh geometry={built.surfaceGeo} renderOrder={3}>
            <meshStandardMaterial
              vertexColors
              flatShading={!smooth}
              side={THREE.DoubleSide}
              roughness={0.62}
              metalness={0.04}
              polygonOffset
              polygonOffsetFactor={-1}
              clippingPlanes={clippingPlanes}
            />
          </mesh>
          {built.wireGeo && (
            <lineSegments geometry={built.wireGeo} renderOrder={4}>
              <lineBasicMaterial color="#000000" transparent opacity={0.35} clippingPlanes={clippingPlanes} />
            </lineSegments>
          )}
          {built.wakeGeo && (
            <lineSegments geometry={built.wakeGeo} renderOrder={4}>
              <lineBasicMaterial
                vertexColors
                transparent
                opacity={0.8}
                depthWrite={false}
                clippingPlanes={clippingPlanes}
              />
            </lineSegments>
          )}
        </group>
      ))}
      {showCG && (
        <mesh position={built.cg} renderOrder={6}>
          <sphereGeometry args={[built.size * 0.008, 16, 12]} />
          <meshBasicMaterial color="#ffffff" />
        </mesh>
      )}
      {showAxes && <axesHelper args={[built.size * 0.25]} />}
    </group>
  )
}

function readCoeff(row: Record<string, number>, keys: string[]): number | undefined {
  for (const k of keys) {
    const v = row[k]
    if (typeof v === 'number' && Number.isFinite(v)) return v
  }
  return undefined
}

const FULL_COEFFS: Array<{ label: string; keys: string[] }> = [
  { label: 'CLtot', keys: ['CLtot', 'CL', 'CLwtot'] },
  { label: 'CDo', keys: ['CDo'] },
  { label: 'CDi', keys: ['CDi'] },
  { label: 'CDtot', keys: ['CDtot', 'CD', 'CDwtot'] },
  { label: 'CStot', keys: ['CStot', 'CS'] },
  { label: 'L/D', keys: ['L/D', 'LoDw'] },
  { label: 'E', keys: ['E'] },
  { label: 'CMx', keys: ['CMxtot', 'CMx'] },
  { label: 'CMy', keys: ['CMytot', 'CMy'] },
  { label: 'CMz', keys: ['CMztot', 'CMz'] },
]

function usefulComment(comment?: string): string {
  if (!comment) return ''
  const s = comment.trim()
  if (!s || /^no comment$/i.test(s) || /^case:\s*\d+$/i.test(s)) return ''
  return s
}

/**
 * Non-blocking corner HUD for VSPAERO `.adb` post-processing.
 * E2E selector invariants preserved:
 *  - Close `✕` button is the FIRST `<button>` inside `[data-testid="cp-field-hud"]`.
 *  - `.vp-cp-select` is exclusively the case `<select>` (option values '0', '1', ...).
 *  - `.vp-cp-metric` strictly renders the 3 headline KPIs (`CL`, `CDtot`, `L/D`).
 */
export function CpFieldHud() {
  const zh = useLocale((s) => s.locale === 'zh')
  const open = useViewer((s) => s.open)
  const name = useViewer((s) => s.name)
  const adb = useViewer((s) => s.adb)
  const error = useViewer((s) => s.error)
  const cases = useViewer((s) => s.cases)
  const polar = useViewer((s) => s.polar)
  const caseIndex = useViewer((s) => s.caseIndex)
  const quantity = useViewer((s) => s.quantity)
  const smooth = useViewer((s) => s.smooth)
  const wireframe = useViewer((s) => s.wireframe)
  const wakes = useViewer((s) => s.wakes)
  const wakeSurfaces = useViewer((s) => s.wakeSurfaces)
  const mirror = useViewer((s) => s.mirror)
  const showCG = useViewer((s) => s.showCG)
  const showAxes = useViewer((s) => s.showAxes)
  const manualRange = useViewer((s) => s.manualRange)
  const setCaseIndex = useViewer((s) => s.setCaseIndex)
  const setQuantity = useViewer((s) => s.setQuantity)
  const setDisplayOption = useViewer((s) => s.setDisplayOption)
  const close = useViewer((s) => s.close)

  const info = useMemo(() => {
    if (!open || !adb) return null
    try {
      const c = adb.getCase(caseIndex)
      const { stats, range } = getEffectiveRange(adb, c, caseIndex, quantity, wakeSurfaces, manualRange)
      const row = polar ? polarRow(polar, c.mach, c.alpha, c.beta) : undefined
      return { c, stats, range, row }
    } catch {
      return null
    }
  }, [open, adb, polar, caseIndex, quantity, wakeSurfaces, manualRange])

  if (!open) return null

  if (!adb || !info) {
    return (
      <div className="vp-cp-hud" data-testid="cp-field-hud" role="alert">
        <div className="vp-cp-head">
          <span className="vp-cp-title" title={name}>
            {zh ? '气动结果加载失败' : 'Aero field error'}{name ? ` · ${name}` : ''}
          </span>
          <Button variant="ghost" size="xs" iconOnly onClick={close} title={zh ? '关闭并恢复视口控制' : 'Close overlay'}>
            ✕
          </Button>
        </div>
        <div style={{ color: 'var(--danger)', lineHeight: 1.45 }}>
          {error || (zh ? '无法解析该 .adb 文件。' : 'Could not parse .adb solution file.')}
        </div>
      </div>
    )
  }

  const h = adb.header
  const isVlm = h.modelType === 1
  const totalCases = Math.max(cases.length, adb.caseCount)
  const fmt = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v.toFixed(3) : '—')
  const fmtRef = (v: number) => (Number.isFinite(v) ? Number(v.toPrecision(5)).toString() : '—')
  const quantityLabel = (q: AdbQuantity): string => {
    if (q === 'cp') return isVlm ? t('viewer.cpVlm') : t('viewer.cp')
    if (q === 'cpSteady') return isVlm ? t('viewer.steadyCpVlm') : t('viewer.steadyCp')
    if (q === 'cpUnsteady') return isVlm ? t('viewer.unsteadyCpVlm') : t('viewer.unsteadyCp')
    if (q === 'gamma') return t('viewer.vorticity')
    return t('viewer.shaded')
  }
  const caseComment = usefulComment(cases[caseIndex]?.comment)
  const autoMode = manualRange === null
  const [rangeMin, rangeMax] = info.range

  return (
    <div className="vp-cp-hud" data-testid="cp-field-hud">
      {/* Header: Close button MUST remain first <button> for E2E contracts */}
      <div className="vp-cp-head">
        <span className="vp-cp-title" title={name}>
          {quantityLabel(quantity)} · {name}
        </span>
        <Button variant="ghost" size="xs" iconOnly onClick={close} title={zh ? '关闭压力场' : 'Close field'}>
          ✕
        </Button>
      </div>

      {/* Case selector + < / > stepping */}
      {totalCases > 0 && (
        <div className="vp-cp-case-row">
          <button
            type="button"
            className="vp-cp-step-btn"
            data-testid="cp-case-prev"
            disabled={caseIndex <= 0}
            title={t('viewer.prevCase')}
            onClick={() => setCaseIndex(caseIndex - 1)}
          >
            ◀
          </button>
          <select
            className="vp-cp-select"
            value={caseIndex}
            onChange={(e) => setCaseIndex(Number(e.target.value))}
            aria-label={zh ? '选择气动工况' : 'Select aero case'}
          >
            {Array.from({ length: totalCases }, (_, idx) => {
              const ci = cases[idx]
              const label = ci
                ? `#${idx + 1} · M=${ci.mach.toFixed(2)} · α=${ci.alpha.toFixed(1)}° · β=${ci.beta.toFixed(1)}°`
                : `${h.timeAccurate ? 'Step' : 'Case'} #${idx + 1}`
              return (
                <option key={idx} value={idx}>
                  {label}
                </option>
              )
            })}
          </select>
          <button
            type="button"
            className="vp-cp-step-btn"
            data-testid="cp-case-next"
            disabled={caseIndex >= totalCases - 1}
            title={t('viewer.nextCase')}
            onClick={() => setCaseIndex(caseIndex + 1)}
          >
            ▶
          </button>
        </div>
      )}
      {caseComment && <div className="vp-cp-comment">{caseComment}</div>}

      {/* 5-Field Quantity Selector (distinct class from .vp-cp-select) */}
      <select
        className="vp-cp-field-select"
        data-testid="cp-quantity-select"
        value={quantity}
        onChange={(e) => setQuantity(e.target.value as AdbQuantity)}
        aria-label={zh ? '物理场切换' : 'Aerodynamic field quantity'}
      >
        <option value="cp">{quantityLabel('cp')}</option>
        <option value="cpSteady">{quantityLabel('cpSteady')}</option>
        <option value="cpUnsteady">{quantityLabel('cpUnsteady')}</option>
        <option value="gamma">{quantityLabel('gamma')}</option>
        <option value="shaded">{quantityLabel('shaded')}</option>
      </select>

      {/* Display Checkboxes (Smooth, Mesh, Wakes, Wake Surfaces, Mirror, CG, Axes) */}
      <div className="vp-cp-toggles" data-testid="cp-display-toggles">
        <label>
          <input type="checkbox" checked={smooth} onChange={(e) => setDisplayOption('smooth', e.target.checked)} />
          <span>{t('viewer.smooth')}</span>
        </label>
        <label>
          <input type="checkbox" checked={wireframe} onChange={(e) => setDisplayOption('wireframe', e.target.checked)} />
          <span>{t('viewer.mesh')}</span>
        </label>
        <label>
          <input type="checkbox" checked={wakes} onChange={(e) => setDisplayOption('wakes', e.target.checked)} />
          <span>{t('viewer.wakes')}</span>
        </label>
        <label>
          <input
            type="checkbox"
            checked={wakeSurfaces}
            onChange={(e) => setDisplayOption('wakeSurfaces', e.target.checked)}
          />
          <span>{t('viewer.wakeSurfaces')}</span>
        </label>
        <label>
          <input type="checkbox" checked={mirror} onChange={(e) => setDisplayOption('mirror', e.target.checked)} />
          <span>{t('viewer.reflect')}</span>
        </label>
        <label>
          <input type="checkbox" checked={showCG} onChange={(e) => setDisplayOption('showCG', e.target.checked)} />
          <span>{t('viewer.cg')}</span>
        </label>
        <label>
          <input type="checkbox" checked={showAxes} onChange={(e) => setDisplayOption('showAxes', e.target.checked)} />
          <span>{t('viewer.axes')}</span>
        </label>
      </div>

      {/* Colorbar + Auto/Manual Min/Max Scale */}
      {quantity !== 'shaded' && (
        <div className="vp-cp-colorbar-wrap">
          <div className="vp-cp-bar" style={{ background: RAMP_CSS }} />
          <div className="vp-cp-scale">
            <span>{rangeMin.toFixed(2)}</span>
            <span>{((rangeMin + rangeMax) * 0.5).toFixed(2)}</span>
            <span>{rangeMax.toFixed(2)}</span>
          </div>
          <div className="vp-cp-range-row">
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}>
              <input
                type="checkbox"
                data-testid="cp-range-auto"
                checked={autoMode}
                onChange={(e) =>
                  setDisplayOption('manualRange', e.target.checked ? null : [info.stats.auto[0], info.stats.auto[1]])
                }
              />
              <span>{t('viewer.autoRange')}</span>
            </label>
            <input
              type="number"
              step="any"
              aria-label={t('viewer.min')}
              data-testid="cp-range-min"
              className="vp-cp-range-input"
              disabled={autoMode}
              value={Number(rangeMin.toFixed(3))}
              onChange={(e) => {
                const v = parseFloat(e.target.value)
                if (Number.isFinite(v)) setDisplayOption('manualRange', [v, Math.max(v + 1e-4, rangeMax)])
              }}
            />
            <input
              type="number"
              step="any"
              aria-label={t('viewer.max')}
              data-testid="cp-range-max"
              className="vp-cp-range-input"
              disabled={autoMode}
              value={Number(rangeMax.toFixed(3))}
              onChange={(e) => {
                const v = parseFloat(e.target.value)
                if (Number.isFinite(v)) setDisplayOption('manualRange', [Math.min(rangeMin, v - 1e-4), v])
              }}
            />
          </div>
        </div>
      )}

      {/* Top 3 Headline KPIs (strictly 3 .vp-cp-metric nodes for E2E contracts) */}
      {info.row && (
        <>
          <div className="vp-cp-metrics">
            <div className="vp-cp-metric">
              <span>CL</span>
              <span>{fmt(readCoeff(info.row, ['CLtot', 'CL', 'CLwtot']))}</span>
            </div>
            <div className="vp-cp-metric">
              <span>CDtot</span>
              <span>{fmt(readCoeff(info.row, ['CDtot', 'CD', 'CDwtot']))}</span>
            </div>
            <div className="vp-cp-metric">
              <span>L/D</span>
              <span>{fmt(readCoeff(info.row, ['L/D', 'LoDw']))}</span>
            </div>
          </div>

          {/* Full 8+ Aerodynamic Coefficients Grid */}
          <div className="vp-cp-coeffs" data-testid="cp-coeffs-grid">
            {FULL_COEFFS.map((item) => {
              const val = readCoeff(info.row!, item.keys)
              if (val === undefined) return null
              return (
                <div key={item.label} className="vp-cp-coeff-row" data-testid={`cp-coeff-${item.label}`}>
                  <span>{item.label}</span>
                  <span>{val.toFixed(4)}</span>
                </div>
              )
            })}
          </div>
        </>
      )}

      {/* Reference Dimensions & Model Metadata */}
      <div className="vp-cp-ref-grid" data-testid="cp-ref-grid">
        <div><span>Sref</span><span>{fmtRef(h.sref)}</span></div>
        <div><span>Bref</span><span>{fmtRef(h.bref)}</span></div>
        <div><span>Cref</span><span>{fmtRef(h.cref)}</span></div>
        <div>
          <span>{t('viewer.modelRow')}</span>
          <span>
            {isVlm ? t('viewer.vlm') : t('viewer.panel')}
            {h.symmetry ? t('viewer.symmetricSuffix') : ''}
          </span>
        </div>
      </div>

      {/* D2 Inviscid Potential-Flow Fidelity Disclosure */}
      <div
        className="vp-cp-comment"
        data-testid="cp-fidelity-note"
        title={
          zh
            ? 'VSPAERO 为无粘势流求解器，不直接求解附面层分离、失速后升力跌落或跨音速激波诱导抖振。'
            : 'VSPAERO solves inviscid potential flow; it does not resolve viscous boundary-layer separation, post-stall lift drop, or transonic shock buffeting.'
        }
      >
        {isVlm
          ? zh
            ? 'L3 无粘涡格法 (VLM) · 附着流假设，不含粘性分离/失速'
            : 'L3 Inviscid VLM · Attached potential flow (no viscous stall)'
          : zh
            ? 'L3 无粘面元法 (Panel) · 势流假设，不含粘性分离/失速'
            : 'L3 Inviscid Panel · Potential flow (no viscous stall)'}
      </div>
    </div>
  )
}
