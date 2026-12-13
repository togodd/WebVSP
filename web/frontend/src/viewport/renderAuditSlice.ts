/** Pure-mesh geometry, seam, mesh-quality, & anisotropic section-slice audits + Canvas2D section sheet.
 *  1:1 contract parity with `agent/native_worker/render_audit.py` and `render_raster.py`. */
import * as THREE from 'three'

export interface PartRenderMeta {
  geom_id?: string
  name: string
  type?: string
  parent_id?: string
  sets?: string[]
  is_negative?: boolean
  has_mixed_polarity?: boolean
}

export interface AuditedPartMesh {
  geom_id?: string
  name: string
  type?: string
  parent_id?: string
  sets: string[]
  is_negative: boolean
  has_mixed_polarity: boolean
  box: THREE.Box3
  surfaceBoxes: THREE.Box3[]
  /** Flattened triangle vertex positions [x0,y0,z0, ...] and index triples across surfaces. */
  verts: Float32Array
  tris: Uint32Array
}

export interface GeometryAuditSummary {
  part_count: number
  part_names: string[]
  scale_threshold_m: number
  overall_bounds: { min: [number, number, number]; max: [number, number, number] }
  detached_parts: { name: string; min_gap_m: number; nearest: string }[]
  asymmetry_warnings: { name: string; y_center: number; side: '+Y' | '-Y'; hint: string }[]
  envelope_overhangs: { name: string; aft_overhang: number; fwd_overhang: number }[]
  width_ratios: Record<string, number>
  part_bounds: { name: string; x: [number, number]; y: [number, number]; z: [number, number] }[]
  top_surface?: ReturnType<typeof sampleTopSurface>
}

export interface MeshQualityAudit {
  total_triangles: number
  degenerate_triangles: number
  open_edges: number
  non_manifold_edges: number
  flagged_parts: {
    name: string
    triangles: number
    degenerate_triangles: number
    open_edges: number
    non_manifold_edges: number
  }[]
}

export interface SeamPairEntry {
  part_a: string
  part_b: string
  relation: 'parent_child' | 'adjacent'
  aabb_gap: number
  min_surface_gap: number
  status: 'contact' | 'near' | 'floating_seam'
  contact_kind?: 'intersecting' | 'enclosed'
}

export interface SeamAudit {
  unsupported_gear?: { name: string; surface: number; min_gap_m: number }[]
  assembly_groups: string[][]
  evaluated_pairs: number
  floating_seam_count: number
  floating_seams: SeamPairEntry[]
  pairs: SeamPairEntry[]
  scope: string
}

export interface SliceStationSegments {
  x: number
  area: number
  /** Per-part (isNegative, flat [y0, z0, y1, z1, ...] segments). */
  parts: { isNegative: boolean; segs: Float64Array }[]
}

export interface SlicePlotData {
  xs: number[]
  areas: number[]
  shAreas: number[] | null
  stations: SliceStationSegments[]
  xMin: number
  xMax: number
  volume: number
  maxArea: number
  searsHaack: Record<string, unknown> | null
}

function roundN(v: number, digits = 3): number {
  const f = 10 ** digits
  return Math.round(v * f) / f
}

function boxGap3D(a: THREE.Box3, b: THREE.Box3): number {
  const dx = Math.max(0, b.min.x - a.max.x, a.min.x - b.max.x)
  const dy = Math.max(0, b.min.y - a.max.y, a.min.y - b.max.y)
  const dz = Math.max(0, b.min.z - a.max.z, a.min.z - b.max.z)
  return Math.hypot(dx, dy, dz)
}

function partGap3D(a: THREE.Box3[], b: THREE.Box3[]): number {
  let best = Infinity
  for (const sa of a) {
    if (sa.isEmpty()) continue
    for (const sb of b) {
      if (sb.isEmpty()) continue
      const g = boxGap3D(sa, sb)
      if (g < best) best = g
    }
  }
  return best
}

// One GEAR geometry may contain an attached nose wheel and unsupported main
// wheels. A single shortest distance for the whole geometry hides that gap.
// Walk the individual surface boxes, including fairings, from the airframe.
// This is a conservative negative screen: overlap does not prove attachment.
function unsupportedGear(parts: AuditedPartMesh[], tolerance: number, contacts: Set<number>[]) {
  const isGear = (p: { type?: string }) => p.type?.toLowerCase() === 'gear'
  if (!parts.some(isGear)) return []
  const boxes = parts.flatMap((p, id) => /^prop(eller)?$/i.test(p.type ?? '') ? [] :
    p.surfaceBoxes.map((box, index) => ({ box, part: p, id, index })))
  if (boxes.length > 512) return [] // bound the quadratic optional screen
  const anchor = boxes.filter(b => !isGear(b.part)).sort((a, b) =>
    (b.box.max.x - b.box.min.x) - (a.box.max.x - a.box.min.x))[0]
  if (!anchor) return []
  const supported = new Set([anchor])
  for (const current of supported) {
    for (const b of boxes) {
      if (supported.has(b)) continue
      // A wing bbox may overlap the leg while its surface is well above it.
      if (current.id !== b.id && !contacts[current.id].has(b.id)) continue
      if (boxGap3D(current.box, b.box) <= tolerance) supported.add(b)
    }
  }
  return boxes.filter(b => isGear(b.part) && !supported.has(b)).slice(0, 6).map(b => ({
    name: b.part.name, surface: b.index,
    min_gap_m: roundN(Math.min(...[...supported].map(other => boxGap3D(b.box, other.box))), 3),
  }))
}

export function computeGeometryAudit(
  partBoxes: { name: string; type?: string; box: THREE.Box3; surfaceBoxes: THREE.Box3[] }[],
  overall: THREE.Box3,
): GeometryAuditSummary {
  const valid = partBoxes.filter(p => !p.box.isEmpty())
  const detached_parts: GeometryAuditSummary['detached_parts'] = []
  const asymmetry_warnings: GeometryAuditSummary['asymmetry_warnings'] = []
  const envelope_overhangs: GeometryAuditSummary['envelope_overhangs'] = []
  const width_ratios: Record<string, number> = {}

  const spanX = overall.max.x - overall.min.x
  const spanY = overall.max.y - overall.min.y
  const spanZ = overall.max.z - overall.min.z
  const lRef = Math.max(spanX, spanY, spanZ, 1e-6)
  const gapThresh = Math.max(0.002 * lRef, 0.01)
  const overhangThresh = Math.max(0.002 * lRef, 0.01)
  const symCenterTol = Math.max(0.002 * lRef, 0.02)
  const symAxisThresh = Math.max(0.05, symCenterTol)

  for (let i = 0; i < valid.length; i++) {
    const p = valid[i]
    if (valid.length > 1) {
      let bestGap = Infinity
      let nearest = ''
      for (let j = 0; j < valid.length; j++) {
        if (i === j) continue
        const g = partGap3D(p.surfaceBoxes, valid[j].surfaceBoxes)
        if (g < bestGap) {
          bestGap = g
          nearest = valid[j].name
        }
      }
      if (bestGap > gapThresh) {
        detached_parts.push({ name: p.name, min_gap_m: roundN(bestGap, 3), nearest })
      }
    }
    const yMin = p.box.min.y
    const yMax = p.box.max.y
    const yCenter = (yMin + yMax) / 2
    if (Math.abs(yCenter) > symAxisThresh && (yMin > symCenterTol || yMax < -symCenterTol)) {
      const hasMirror = valid.some((o, j) => {
        if (j === i) return false
        const oYc = (o.box.min.y + o.box.max.y) / 2
        const onOppositeSide = yCenter > 0
          ? (o.box.max.y < symCenterTol && oYc < -symAxisThresh)
          : (o.box.min.y > -symCenterTol && oYc > symAxisThresh)
        if (!onOppositeSide) return false
        return Math.abs(oYc + yCenter) < Math.max(0.25, 0.15 * Math.abs(yCenter))
      })
      if (!hasMirror) {
        asymmetry_warnings.push({
          name: p.name,
          y_center: roundN(yCenter, 3),
          side: yCenter > 0 ? '+Y' : '-Y',
          hint: 'Single-sided off-center part (no mirror copy on opposite side); pass sym="xz" if paired.',
        })
      }
    }
  }

  const centerlineParts = valid.filter(p => p.surfaceBoxes.some(s => s.min.y <= symAxisThresh && s.max.y >= -symAxisThresh))
  const isWingType = (p: { type?: string }) => (p.type ?? '').toUpperCase() === 'WING'
  const isBodyType = (p: { type?: string }) => /^(FUSELAGE|POD|STACK|BODY)$/i.test(p.type ?? '')
  const nonWingCenterline = centerlineParts.filter(p => !isWingType(p))
  const fusePart =
    nonWingCenterline.find(p => /^fuselage$|^body$|^机身$/i.test(p.name))
    ?? nonWingCenterline
      .filter(p => /fuse|body|hull|机身/i.test(p.name) && !/canopy|cockpit|intake|inlet|chin|座舱|进气/i.test(p.name))
      .sort((a, b) => (b.box.max.x - b.box.min.x) - (a.box.max.x - a.box.min.x))[0]
    ?? nonWingCenterline
      .filter(p => isBodyType(p) && !/canopy|cockpit|intake|inlet|chin|座舱|进气/i.test(p.name))
      .sort((a, b) => (b.box.max.x - b.box.min.x) - (a.box.max.x - a.box.min.x))[0]
    ?? (nonWingCenterline.every(p => !p.type)
      ? [...nonWingCenterline]
          .filter(p => !/wing|tail|fin|stab|canard|rudder|翼|尾/i.test(p.name))
          .sort((a, b) => (b.box.max.x - b.box.min.x) - (a.box.max.x - a.box.min.x))[0]
      : undefined)

  if (fusePart) {
    const fuseWidth = fusePart.box.max.y - fusePart.box.min.y
    for (const p of valid) {
      if (p === fusePart) continue
      const aft = Math.max(0, p.box.max.x - fusePart.box.max.x)
      const fwd = Math.max(0, fusePart.box.min.x - p.box.min.x)
      if (aft > overhangThresh || fwd > overhangThresh) {
        envelope_overhangs.push({ name: p.name, aft_overhang: roundN(aft, 3), fwd_overhang: roundN(fwd, 3) })
      }
      if (fuseWidth > 1e-3 && /canopy|cockpit|bubble|座舱/i.test(p.name)) {
        width_ratios.canopy_to_fuselage_width = roundN((p.box.max.y - p.box.min.y) / fuseWidth, 3)
      }
      if (fuseWidth > 1e-3 && /intake|inlet|chin|进气/i.test(p.name)) {
        width_ratios.intake_to_fuselage_width = roundN((p.box.max.y - p.box.min.y) / fuseWidth, 3)
      }
    }
  }

  return {
    part_count: valid.length,
    part_names: valid.map(p => p.name).slice(0, 24),
    scale_threshold_m: roundN(gapThresh, 4),
    overall_bounds: {
      min: [roundN(overall.min.x, 3), roundN(overall.min.y, 3), roundN(overall.min.z, 3)],
      max: [roundN(overall.max.x, 3), roundN(overall.max.y, 3), roundN(overall.max.z, 3)],
    },
    detached_parts: detached_parts.slice(0, 12),
    asymmetry_warnings: asymmetry_warnings.slice(0, 12),
    envelope_overhangs: envelope_overhangs.slice(0, 12),
    width_ratios,
    part_bounds: valid.slice(0, 24).map(p => ({
      name: p.name,
      x: [roundN(p.box.min.x, 2), roundN(p.box.max.x, 2)],
      y: [roundN(p.box.min.y, 2), roundN(p.box.max.y, 2)],
      z: [roundN(p.box.min.z, 2), roundN(p.box.max.z, 2)],
    })),
  }
}

export function computeMeshQuality(parts: AuditedPartMesh[]): MeshQualityAudit {
  let total_triangles = 0
  let degenerate_triangles = 0
  let open_edges = 0
  let non_manifold_edges = 0
  const flagged_parts: MeshQualityAudit['flagged_parts'] = []

  for (const p of parts) {
    const nTris = Math.floor(p.tris.length / 3)
    if (nTris === 0) continue
    total_triangles += nTris
    let nDegen = 0
    // Weld coincident vertices at 1e-4 precision for seam-invariant edge counts.
    const vCount = Math.floor(p.verts.length / 3)
    const weldIds = new Int32Array(vCount)
    const weldMap = new Map<string, number>()
    let nextId = 0
    for (let i = 0; i < vCount; i++) {
      const k = `${Math.round(p.verts[i * 3] * 1e4)},${Math.round(p.verts[i * 3 + 1] * 1e4)},${Math.round(p.verts[i * 3 + 2] * 1e4)}`
      let id = weldMap.get(k)
      if (id === undefined) {
        id = nextId++
        weldMap.set(k, id)
      }
      weldIds[i] = id
    }
    const edgeCounts = new Map<string, number>()
    const bump = (a: number, b: number) => {
      const key = a < b ? `${a}:${b}` : `${b}:${a}`
      edgeCounts.set(key, (edgeCounts.get(key) ?? 0) + 1)
    }
    for (let t = 0; t < nTris; t++) {
      const i0 = p.tris[t * 3]
      const i1 = p.tris[t * 3 + 1]
      const i2 = p.tris[t * 3 + 2]
      const ax = p.verts[i0 * 3], ay = p.verts[i0 * 3 + 1], az = p.verts[i0 * 3 + 2]
      const bx = p.verts[i1 * 3] - ax, by = p.verts[i1 * 3 + 1] - ay, bz = p.verts[i1 * 3 + 2] - az
      const cx = p.verts[i2 * 3] - ax, cy = p.verts[i2 * 3 + 1] - ay, cz = p.verts[i2 * 3 + 2] - az
      const nx = by * cz - bz * cy
      const ny = bz * cx - bx * cz
      const nz = bx * cy - by * cx
      if (0.5 * Math.hypot(nx, ny, nz) < 1e-10) nDegen++
      const w0 = weldIds[i0], w1 = weldIds[i1], w2 = weldIds[i2]
      if (w0 !== w1 && w1 !== w2 && w0 !== w2) {
        bump(w0, w1)
        bump(w1, w2)
        bump(w2, w0)
      }
    }
    let nOpen = 0
    let nNm = 0
    for (const c of edgeCounts.values()) {
      if (c === 1) nOpen++
      else if (c > 2) nNm++
    }
    degenerate_triangles += nDegen
    open_edges += nOpen
    non_manifold_edges += nNm
    if (nDegen > 0 || nOpen > 0 || nNm > 0) {
      flagged_parts.push({
        name: p.name,
        triangles: nTris,
        degenerate_triangles: nDegen,
        open_edges: nOpen,
        non_manifold_edges: nNm,
      })
    }
  }
  return {
    total_triangles,
    degenerate_triangles,
    open_edges,
    non_manifold_edges,
    flagged_parts: flagged_parts.slice(0, 12),
  }
}

interface OverlapTris {
  /** Flat array of length count * 9: [v0x,v0y,v0z, v1x,v1y,v1z, v2x,v2y,v2z, ...] */
  coords: Float64Array
  /** Flat per-tri AABB of length count * 6: [minx,miny,minz, maxx,maxy,maxz, ...] */
  boxes: Float64Array
  count: number
}

function selectOverlapTris(
  verts: Float32Array,
  tris: Uint32Array,
  minX: number, minY: number, minZ: number,
  maxX: number, maxY: number, maxZ: number,
  limit = 512,
): OverlapTris {
  const nTris = Math.floor(tris.length / 3)
  const hitIndices: number[] = []
  for (let t = 0; t < nTris; t++) {
    const i0 = tris[t * 3] * 3
    const i1 = tris[t * 3 + 1] * 3
    const i2 = tris[t * 3 + 2] * 3
    const x0 = verts[i0], y0 = verts[i0 + 1], z0 = verts[i0 + 2]
    const x1 = verts[i1], y1 = verts[i1 + 1], z1 = verts[i1 + 2]
    const x2 = verts[i2], y2 = verts[i2 + 1], z2 = verts[i2 + 2]
    const tMinX = Math.min(x0, x1, x2), tMaxX = Math.max(x0, x1, x2)
    if (tMinX > maxX || tMaxX < minX) continue
    const tMinY = Math.min(y0, y1, y2), tMaxY = Math.max(y0, y1, y2)
    if (tMinY > maxY || tMaxY < minY) continue
    const tMinZ = Math.min(z0, z1, z2), tMaxZ = Math.max(z0, z1, z2)
    if (tMinZ > maxZ || tMaxZ < minZ) continue
    hitIndices.push(t)
  }
  const useAllFallback = hitIndices.length === 0 && nTris > 0
  const srcCount = useAllFallback ? Math.min(256, nTris) : Math.min(limit, hitIndices.length)
  const coords = new Float64Array(srcCount * 9)
  const boxes = new Float64Array(srcCount * 6)
  for (let k = 0; k < srcCount; k++) {
    const t = useAllFallback
      ? k
      : hitIndices.length <= limit
      ? hitIndices[k]
      : hitIndices[Math.floor((k * (hitIndices.length - 1)) / (srcCount - 1))]
    const i0 = tris[t * 3] * 3
    const i1 = tris[t * 3 + 1] * 3
    const i2 = tris[t * 3 + 2] * 3
    const x0 = verts[i0], y0 = verts[i0 + 1], z0 = verts[i0 + 2]
    const x1 = verts[i1], y1 = verts[i1 + 1], z1 = verts[i1 + 2]
    const x2 = verts[i2], y2 = verts[i2 + 1], z2 = verts[i2 + 2]
    const o = k * 9
    coords[o] = x0; coords[o + 1] = y0; coords[o + 2] = z0
    coords[o + 3] = x1; coords[o + 4] = y1; coords[o + 5] = z1
    coords[o + 6] = x2; coords[o + 7] = y2; coords[o + 8] = z2
    const b = k * 6
    boxes[b] = Math.min(x0, x1, x2); boxes[b + 1] = Math.min(y0, y1, y2); boxes[b + 2] = Math.min(z0, z1, z2)
    boxes[b + 3] = Math.max(x0, x1, x2); boxes[b + 4] = Math.max(y0, y1, y2); boxes[b + 5] = Math.max(z0, z1, z2)
  }
  return { coords, boxes, count: srcCount }
}

function segmentIntersectsTri(
  p0x: number, p0y: number, p0z: number,
  p1x: number, p1y: number, p1z: number,
  v0x: number, v0y: number, v0z: number,
  v1x: number, v1y: number, v1z: number,
  v2x: number, v2y: number, v2z: number,
): boolean {
  const dx = p1x - p0x, dy = p1y - p0y, dz = p1z - p0z
  const e1x = v1x - v0x, e1y = v1y - v0y, e1z = v1z - v0z
  const e2x = v2x - v0x, e2y = v2y - v0y, e2z = v2z - v0z
  const hx = dy * e2z - dz * e2y
  const hy = dz * e2x - dx * e2z
  const hz = dx * e2y - dy * e2x
  const det = e1x * hx + e1y * hy + e1z * hz
  if (Math.abs(det) <= 1e-12) return false
  const invDet = 1 / det
  const sx = p0x - v0x, sy = p0y - v0y, sz = p0z - v0z
  const u = (sx * hx + sy * hy + sz * hz) * invDet
  if (u < -1e-7 || u > 1 + 1e-7) return false
  const qx = sy * e1z - sz * e1y
  const qy = sz * e1x - sx * e1z
  const qz = sx * e1y - sy * e1x
  const v = (dx * qx + dy * qy + dz * qz) * invDet
  if (v < -1e-7 || u + v > 1 + 1e-7) return false
  const t = (e2x * qx + e2y * qy + e2z * qz) * invDet
  return t >= -1e-7 && t <= 1 + 1e-7
}

function trisIntersect(ta: OverlapTris, tb: OverlapTris): boolean {
  const ac = ta.coords, ab = ta.boxes
  const bc = tb.coords, bb = tb.boxes
  let tested = 0
  for (let a = 0; a < ta.count; a++) {
    const ab0 = a * 6
    const aMinX = ab[ab0], aMinY = ab[ab0 + 1], aMinZ = ab[ab0 + 2]
    const aMaxX = ab[ab0 + 3], aMaxY = ab[ab0 + 4], aMaxZ = ab[ab0 + 5]
    const ao = a * 9
    const ax0 = ac[ao], ay0 = ac[ao + 1], az0 = ac[ao + 2]
    const ax1 = ac[ao + 3], ay1 = ac[ao + 4], az1 = ac[ao + 5]
    const ax2 = ac[ao + 6], ay2 = ac[ao + 7], az2 = ac[ao + 8]
    for (let b = 0; b < tb.count; b++) {
      const bb0 = b * 6
      if (aMinX > bb[bb0 + 3] || aMaxX < bb[bb0] || aMinY > bb[bb0 + 4] || aMaxY < bb[bb0 + 1] || aMinZ > bb[bb0 + 5] || aMaxZ < bb[bb0 + 2]) {
        continue
      }
      if (++tested > 24000) return false
      const bo = b * 9
      const bx0 = bc[bo], by0 = bc[bo + 1], bz0 = bc[bo + 2]
      const bx1 = bc[bo + 3], by1 = bc[bo + 4], bz1 = bc[bo + 5]
      const bx2 = bc[bo + 6], by2 = bc[bo + 7], bz2 = bc[bo + 8]
      if (
        segmentIntersectsTri(ax0, ay0, az0, ax1, ay1, az1, bx0, by0, bz0, bx1, by1, bz1, bx2, by2, bz2)
        || segmentIntersectsTri(ax1, ay1, az1, ax2, ay2, az2, bx0, by0, bz0, bx1, by1, bz1, bx2, by2, bz2)
        || segmentIntersectsTri(ax2, ay2, az2, ax0, ay0, az0, bx0, by0, bz0, bx1, by1, bz1, bx2, by2, bz2)
        || segmentIntersectsTri(bx0, by0, bz0, bx1, by1, bz1, ax0, ay0, az0, ax1, ay1, az1, ax2, ay2, az2)
        || segmentIntersectsTri(bx1, by1, bz1, bx2, by2, bz2, ax0, ay0, az0, ax1, ay1, az1, ax2, ay2, az2)
        || segmentIntersectsTri(bx2, by2, bz2, bx0, by0, bz0, ax0, ay0, az0, ax1, ay1, az1, ax2, ay2, az2)
      ) {
        return true
      }
    }
  }
  return false
}

function pointInsideMesh(px: number, py: number, pz: number, verts: Float32Array, tris: Uint32Array): boolean {
  const nTris = Math.floor(tris.length / 3)
  const dx = 1.0, dy = 1.3729e-5, dz = 2.9173e-5
  let hits = 0
  for (let t = 0; t < nTris; t++) {
    const i0 = tris[t * 3] * 3
    const i1 = tris[t * 3 + 1] * 3
    const i2 = tris[t * 3 + 2] * 3
    const v0x = verts[i0], v0y = verts[i0 + 1], v0z = verts[i0 + 2]
    const e1x = verts[i1] - v0x, e1y = verts[i1 + 1] - v0y, e1z = verts[i1 + 2] - v0z
    const e2x = verts[i2] - v0x, e2y = verts[i2 + 1] - v0y, e2z = verts[i2 + 2] - v0z
    const hx = dy * e2z - dz * e2y
    const hy = dz * e2x - dx * e2z
    const hz = dx * e2y - dy * e2x
    const det = e1x * hx + e1y * hy + e1z * hz
    if (Math.abs(det) <= 1e-12) continue
    const invDet = 1 / det
    const sx = px - v0x, sy = py - v0y, sz = pz - v0z
    const u = (sx * hx + sy * hy + sz * hz) * invDet
    if (u < 0 || u > 1) continue
    const qx = sy * e1z - sz * e1y
    const qy = sz * e1x - sx * e1z
    const qz = sx * e1y - sy * e1x
    const v = (dx * qx + dy * qy + dz * qz) * invDet
    if (v < 0 || u + v > 1) continue
    const dist = (e2x * qx + e2y * qy + e2z * qz) * invDet
    if (dist > 1e-9) hits++
  }
  return (hits % 2) === 1
}

function pointToTriDistSq(
  px: number, py: number, pz: number,
  ax: number, ay: number, az: number,
  bx: number, by: number, bz: number,
  cx: number, cy: number, cz: number,
): number {
  const abx = bx - ax, aby = by - ay, abz = bz - az
  const acx = cx - ax, acy = cy - ay, acz = cz - az
  const apx = px - ax, apy = py - ay, apz = pz - az
  const d1 = abx * apx + aby * apy + abz * apz
  const d2 = acx * apx + acy * apy + acz * apz
  if (d1 <= 0 && d2 <= 0) return apx * apx + apy * apy + apz * apz

  const bpx = px - bx, bpy = py - by, bpz = pz - bz
  const d3 = abx * bpx + aby * bpy + abz * bpz
  const d4 = acx * bpx + acy * bpy + acz * bpz
  if (d3 >= 0 && d4 <= d3) return bpx * bpx + bpy * bpy + bpz * bpz

  const vc = d1 * d4 - d3 * d2
  if (vc <= 0 && d1 >= 0 && d3 <= 0 && (d1 - d3) > 1e-18) {
    const v = d1 / (d1 - d3)
    const dx = px - (ax + v * abx), dy = py - (ay + v * aby), dz = pz - (az + v * abz)
    return dx * dx + dy * dy + dz * dz
  }

  const cpx = px - cx, cpy = py - cy, cpz = pz - cz
  const d5 = abx * cpx + aby * cpy + abz * cpz
  const d6 = acx * cpx + acy * cpy + acz * cpz
  if (d6 >= 0 && d5 <= d6) return cpx * cpx + cpy * cpy + cpz * cpz

  const vb = d5 * d2 - d1 * d6
  if (vb <= 0 && d2 >= 0 && d6 <= 0 && (d2 - d6) > 1e-18) {
    const w = d2 / (d2 - d6)
    const dx = px - (ax + w * acx), dy = py - (ay + w * acy), dz = pz - (az + w * acz)
    return dx * dx + dy * dy + dz * dz
  }

  const va = d3 * d6 - d5 * d4
  if (va <= 0 && (d4 - d3) >= 0 && (d5 - d6) >= 0 && ((d4 - d3) + (d5 - d6)) > 1e-18) {
    const w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
    const dx = px - (bx + w * (cx - bx)), dy = py - (by + w * (cy - by)), dz = pz - (bz + w * (cz - bz))
    return dx * dx + dy * dy + dz * dz
  }

  const denom = va + vb + vc
  const inv = Math.abs(denom) > 1e-18 ? 1 / denom : 0
  const v = vb * inv, w = vc * inv
  const dx = px - (ax + abx * v + acx * w)
  const dy = py - (ay + aby * v + acy * w)
  const dz = pz - (az + abz * v + acz * w)
  return dx * dx + dy * dy + dz * dz
}

function minOverlapVertsToTrisDist(src: OverlapTris, dst: OverlapTris): number {
  const totalPts = src.count * 3
  if (totalPts === 0 || dst.count === 0) return Infinity
  const nSample = Math.min(128, totalPts)
  const dc = dst.coords
  let bestSq = Infinity
  for (let k = 0; k < nSample; k++) {
    const pIdx = totalPts <= 128 ? k : Math.floor((k * (totalPts - 1)) / (nSample - 1))
    const po = pIdx * 3
    const px = src.coords[po], py = src.coords[po + 1], pz = src.coords[po + 2]
    for (let t = 0; t < dst.count; t++) {
      const o = t * 9
      const d2 = pointToTriDistSq(
        px, py, pz,
        dc[o], dc[o + 1], dc[o + 2],
        dc[o + 3], dc[o + 4], dc[o + 5],
        dc[o + 6], dc[o + 7], dc[o + 8],
      )
      if (d2 < bestSq) {
        bestSq = d2
        if (bestSq <= 1e-16) return 0
      }
    }
  }
  return Math.sqrt(Math.max(0, bestSq))
}

export function computeSeamAudit(parts: AuditedPartMesh[], overall: THREE.Box3): SeamAudit {
  const lRef = Math.max(overall.max.x - overall.min.x, overall.max.y - overall.min.y, overall.max.z - overall.min.z, 1e-6)
  const contactTol = Math.max(0.002 * lRef, 0.01)
  const floatTol = Math.max(0.005 * lRef, 0.02)
  const nearAabb = Math.max(0.03 * lRef, 0.15)
  const byGid = new Map<string, number>()
  parts.forEach((p, idx) => { if (p.geom_id) byGid.set(p.geom_id, idx) })

  const pairs: SeamPairEntry[] = []
  // Use part indices, not display names (which can repeat). Keep the full
  // graph before truncating pair diagnostics for the tool receipt.
  // A blade mesh can start outside the hub. Neither require blade contact
  // nor let a rotor disk bridge two otherwise disconnected structures.
  const group = parts.map((p, i) => /^prop(eller)?$/i.test(p.type ?? '') ? -1 : i)
  const contacts = parts.map(() => new Set<number>())
  const floating: SeamPairEntry[] = []
  for (let i = 0; i < parts.length; i++) {
    const pi = parts[i]
    for (let j = i + 1; j < parts.length; j++) {
      const pj = parts[j]
      const isPc = (pi.parent_id && byGid.get(pi.parent_id) === j) || (pj.parent_id && byGid.get(pj.parent_id) === i)
      const aabbGap = partGap3D(pi.surfaceBoxes, pj.surfaceBoxes)
      if (!isPc && aabbGap > nearAabb) continue
      if (pi.verts.length < 3 || pj.verts.length < 3 || pi.tris.length < 3 || pj.tris.length < 3) continue

      const pad = Math.max(aabbGap, 0) + floatTol + 1e-4
      const ovMinX = Math.max(pi.box.min.x, pj.box.min.x) - pad
      const ovMinY = Math.max(pi.box.min.y, pj.box.min.y) - pad
      const ovMinZ = Math.max(pi.box.min.z, pj.box.min.z) - pad
      const ovMaxX = Math.min(pi.box.max.x, pj.box.max.x) + pad
      const ovMaxY = Math.min(pi.box.max.y, pj.box.max.y) + pad
      const ovMaxZ = Math.min(pi.box.max.z, pj.box.max.z) + pad
      const taOv = selectOverlapTris(pi.verts, pi.tris, ovMinX, ovMinY, ovMinZ, ovMaxX, ovMaxY, ovMaxZ, 512)
      const tbOv = selectOverlapTris(pj.verts, pj.tris, ovMinX, ovMinY, ovMinZ, ovMaxX, ovMaxY, ovMaxZ, 512)

      const aabbOverlaps = aabbGap <= contactTol
      let minSurfGap: number
      let contactKind: 'intersecting' | 'enclosed' | undefined
      if (aabbOverlaps && trisIntersect(taOv, tbOv)) {
        minSurfGap = 0
        contactKind = 'intersecting'
      } else if (
        aabbGap <= 1e-9
        && pi.box.min.x >= pj.box.min.x - 1e-6 && pi.box.min.y >= pj.box.min.y - 1e-6 && pi.box.min.z >= pj.box.min.z - 1e-6
        && pi.box.max.x <= pj.box.max.x + 1e-6 && pi.box.max.y <= pj.box.max.y + 1e-6 && pi.box.max.z <= pj.box.max.z + 1e-6
        && pointInsideMesh(pi.verts[0], pi.verts[1], pi.verts[2], pj.verts, pj.tris)
      ) {
        minSurfGap = 0
        contactKind = 'enclosed'
      } else if (
        aabbGap <= 1e-9
        && pj.box.min.x >= pi.box.min.x - 1e-6 && pj.box.min.y >= pi.box.min.y - 1e-6 && pj.box.min.z >= pi.box.min.z - 1e-6
        && pj.box.max.x <= pi.box.max.x + 1e-6 && pj.box.max.y <= pi.box.max.y + 1e-6 && pj.box.max.z <= pi.box.max.z + 1e-6
        && pointInsideMesh(pj.verts[0], pj.verts[1], pj.verts[2], pi.verts, pi.tris)
      ) {
        minSurfGap = 0
        contactKind = 'enclosed'
      } else {
        minSurfGap = Math.min(minOverlapVertsToTrisDist(taOv, tbOv), minOverlapVertsToTrisDist(tbOv, taOv))
      }

      if (aabbOverlaps && minSurfGap <= contactTol && group[i] >= 0 && group[j] >= 0) {
        contacts[i].add(j)
        contacts[j].add(i)
        if (group[i] !== group[j]) {
          const from = group[j]
          for (let k = 0; k < group.length; k++) if (group[k] === from) group[k] = group[i]
        }
      }
      const status: SeamPairEntry['status'] = aabbOverlaps && minSurfGap > floatTol
        ? 'floating_seam'
        : minSurfGap <= floatTol
        ? 'contact'
        : 'near'
      const entry: SeamPairEntry = {
        part_a: pi.name,
        part_b: pj.name,
        relation: isPc ? 'parent_child' : 'adjacent',
        aabb_gap: roundN(aabbGap, 4),
        min_surface_gap: roundN(minSurfGap, 4),
        status,
        ...(contactKind ? { contact_kind: contactKind } : {}),
      }
      pairs.push(entry)
      if (status === 'floating_seam') floating.push(entry)
    }
  }
  const contactNeighbors = new Map<string, Set<string>>()
  const addContact = (a: string, b: string) => {
    let s = contactNeighbors.get(a)
    if (!s) { s = new Set(); contactNeighbors.set(a, s) }
    s.add(b)
  }
  for (const e of pairs) {
    if (e.status === 'contact') {
      addContact(e.part_a, e.part_b)
      addContact(e.part_b, e.part_a)
    }
  }
  // Two separate adjacent parts (e.g. MainWing & HTail) that both already contact a common body
  // are distinct attached surfaces, not a floating seam between each other.
  floating.length = 0
  for (const e of pairs) {
    if (e.status === 'floating_seam') {
      if (e.relation === 'adjacent') {
        const na = contactNeighbors.get(e.part_a)
        const nb = contactNeighbors.get(e.part_b)
        if (na && nb && [...na].some(x => nb.has(x))) {
          e.status = 'near'
          continue
        }
      }
      floating.push(e)
    }
  }
  pairs.sort((a, b) => (a.status === 'floating_seam' ? 0 : 1) - (b.status === 'floating_seam' ? 0 : 1) || a.min_surface_gap - b.min_surface_gap)
  const unsupported = unsupportedGear(parts, contactTol, contacts)
  return {
    ...(unsupported.length ? { unsupported_gear: unsupported } : {}),
    assembly_groups: [...new Set(group)].filter(id => id >= 0).map(id => parts.filter((_, i) => group[i] === id).map(p => p.name)),
    evaluated_pairs: pairs.length,
    floating_seam_count: floating.length,
    floating_seams: floating.slice(0, 8),
    pairs: pairs.slice(0, 16),
    scope: 'Sampled mesh intersection, containment & proximity. Assembly groups exclude propellers and use the geometry gap tolerance.',
  }
}

function sliceTrianglesAtX(verts: Float32Array, tris: Uint32Array, xPlane: number): Float64Array {
  const nTris = Math.floor(tris.length / 3)
  const out: number[] = []
  const eps = 1e-11
  for (let t = 0; t < nTris; t++) {
    const i0 = tris[t * 3] * 3
    const i1 = tris[t * 3 + 1] * 3
    const i2 = tris[t * 3 + 2] * 3
    let d0 = verts[i0] - xPlane; if (d0 === 0) d0 = eps
    let d1 = verts[i1] - xPlane; if (d1 === 0) d1 = eps
    let d2 = verts[i2] - xPlane; if (d2 === 0) d2 = eps
    const s0 = d0 > 0, s1 = d1 > 0, s2 = d2 > 0
    if (s0 === s1 && s1 === s2) continue
    let ia = i2, da = d2, ib = i0, db = d0, ic = i1, dc = d1
    if (s0 !== s1 && s0 !== s2) {
      ia = i0; da = d0; ib = i1; db = d1; ic = i2; dc = d2
    } else if (s1 !== s0 && s1 !== s2) {
      ia = i1; da = d1; ib = i2; db = d2; ic = i0; dc = d0
    }
    const tab = da / (da - db)
    const tac = da / (da - dc)
    out.push(
      verts[ia + 1] + tab * (verts[ib + 1] - verts[ia + 1]),
      verts[ia + 2] + tab * (verts[ib + 2] - verts[ia + 2]),
      verts[ia + 1] + tac * (verts[ic + 1] - verts[ia + 1]),
      verts[ia + 2] + tac * (verts[ic + 2] - verts[ia + 2]),
    )
  }
  return new Float64Array(out)
}

/** Independent of render colors, outlines and camera resolution. Sample +Z first hits on X sections. */
export function sampleTopSurface(parts: AuditedPartMesh[], bounds: THREE.Box3) {
  const nx = 64, ny = 192
  const dx = (bounds.max.x - bounds.min.x) / nx, dy = (bounds.max.y - bounds.min.y) / ny
  if (dx <= 0 || dy <= 0 || parts.length > 24 || parts.some(p => p.is_negative || p.has_mixed_polarity)) return
  const exposure = parts.map(p => ({ name: p.name, projected: 0, visible: 0, left: 0, right: 0 }))
  const joins = new Map<number, { angles: number[]; jumps: number }>()
  const heights = new Float64Array(nx * ny).fill(-Infinity), owners = new Int32Array(nx * ny).fill(-1)
  const local = new Float64Array(ny)
  let budget = 2_000_000
  for (let i = 0; i < nx; i++) {
    const x = bounds.min.x + (i + 0.5) * dx
    const depth = heights.subarray(i * ny, (i + 1) * ny)
    const owner = owners.subarray(i * ny, (i + 1) * ny)
    for (const [id, p] of parts.entries()) {
      if (x < p.box.min.x || x > p.box.max.x) continue
      const segs = sliceTrianglesAtX(p.verts, p.tris, x)
      local.fill(-Infinity)
      for (let k = 0; k < segs.length; k += 4) {
        const y0 = segs[k], z0 = segs[k + 1], y1 = segs[k + 2], z1 = segs[k + 3]
        const lo = Math.max(0, Math.ceil((Math.min(y0, y1) - bounds.min.y) / dy - 0.5))
        const hi = Math.min(ny, Math.ceil((Math.max(y0, y1) - bounds.min.y) / dy - 0.5))
        budget -= hi - lo
        if (budget < 0) return
        for (let j = lo; j < hi; j++) {
          const t = (bounds.min.y + (j + 0.5) * dy - y0) / (y1 - y0)
          local[j] = Math.max(local[j], z0 + t * (z1 - z0))
        }
      }
      for (let j = 0; j < ny; j++) {
        if (!Number.isFinite(local[j])) continue
        exposure[id].projected++
        if (local[j] > depth[j]) {
          depth[j] = local[j]
          owner[j] = id
        } else if (local[j] === depth[j]) owner[j] = -1 // coincident: no unique winner
      }
    }
    for (let j = 0; j < ny; j++) {
      const a = owner[j]
      if (a < 0) continue
      exposure[a].visible++
      if (bounds.min.y + (j + 0.5) * dy < 0) exposure[a].left++
      else exposure[a].right++
    }
  }
  // Two samples of the same patch on each side. Separate depth jumps from slope estimates.
  function crossing(k: number, stride: number, pitch: number) {
    const a = owners[k], b = owners[k + stride]
    if (a < 0 || b < 0 || a === b || owners[k - stride] !== a || owners[k + 2 * stride] !== b) return
    const key = (Math.min(a, b) * parts.length + Math.max(a, b)) * 2 + Number(stride === 1)
    const row = joins.get(key) ?? { angles: [] as number[], jumps: 0 }
    if (Math.abs(heights[k + stride] - heights[k]) > pitch) row.jumps++
    else {
      const before = Math.atan2(heights[k] - heights[k - stride], pitch)
      const after = Math.atan2(heights[k + 2 * stride] - heights[k + stride], pitch)
      row.angles.push(Math.abs(before - after) * 180 / Math.PI)
    }
    joins.set(key, row)
  }
  for (let i = 0; i < nx; i++) for (let j = 0; j < ny; j++) {
    if (j > 0 && j + 2 < ny) crossing(i * ny + j, 1, dy)
    if (i > 0 && i + 2 < nx) crossing(i * ny + j, ny, dx)
  }
  const boundaries = [...joins].map(([key, { angles, jumps }]) => ({
    parts: [parts[Math.floor(key / 2 / parts.length)].name, parts[Math.floor(key / 2) % parts.length].name],
    axis: key % 2 ? 'y' : 'x', samples: angles.length, jumps,
    p90_slope_change_deg: angles.length >= 4 ? roundN(angles.sort((a, b) => a - b)[Math.ceil(0.9 * angles.length) - 1], 1) : null,
  })).filter(r => r.samples + r.jumps >= 4)
    .sort((a, b) => b.samples + b.jumps - a.samples - a.jumps).slice(0, 16)
  return { nx, ny, exposure, boundaries }
}

function scanlineEvenOddFill(
  segs: Float64Array,
  yMin: number,
  dy: number,
  zMin: number,
  dz: number,
  gridRes: number,
  targetMask: Uint8Array,
): boolean {
  const nSegs = Math.floor(segs.length / 4)
  if (nSegs === 0) return false
  const zLo: number[] = []
  const zHi: number[] = []
  const yLo: number[] = []
  const yHi: number[] = []
  const rLo: number[] = []
  const rHi: number[] = []
  let minRow = gridRes
  let maxRow = 0
  for (let s = 0; s < nSegs; s++) {
    let ya = segs[s * 4], za = segs[s * 4 + 1]
    let yb = segs[s * 4 + 2], zb = segs[s * 4 + 3]
    if (Math.abs(zb - za) <= 1e-12) continue
    if (za > zb) { [ya, yb] = [yb, ya]; [za, zb] = [zb, za] }
    const rl = Math.max(0, Math.min(gridRes, Math.ceil((za - zMin) / dz - 0.5)))
    const rh = Math.max(0, Math.min(gridRes, Math.ceil((zb - zMin) / dz - 0.5)))
    if (rh <= rl) continue
    zLo.push(za); zHi.push(zb); yLo.push(ya); yHi.push(yb); rLo.push(rl); rHi.push(rh)
    if (rl < minRow) minRow = rl
    if (rh > maxRow) maxRow = rh
  }
  const activeCount = zLo.length
  if (activeCount === 0) return false
  const invDy = 1 / dy
  let openDetected = false
  const crossings: number[] = []
  for (let row = minRow; row < maxRow; row++) {
    crossings.length = 0
    const zr = zMin + (row + 0.5) * dz
    for (let k = 0; k < activeCount; k++) {
      if (rLo[k] <= row && row < rHi[k]) {
        const t = (zr - zLo[k]) / (zHi[k] - zLo[k])
        crossings.push(yLo[k] + t * (yHi[k] - yLo[k]))
      }
    }
    if (crossings.length === 0) continue
    crossings.sort((a, b) => a - b)
    if (crossings.length % 2 !== 0) openDetected = true
    const pairs = Math.floor(crossings.length / 2)
    const rowOff = row * gridRes
    for (let p = 0; p < pairs; p++) {
      const c0 = Math.max(0, Math.min(gridRes, Math.floor((crossings[2 * p] - yMin) * invDy)))
      const c1 = Math.max(0, Math.min(gridRes, Math.ceil((crossings[2 * p + 1] - yMin) * invDy)))
      for (let c = c0; c < c1; c++) targetMask[rowOff + c] = 1
    }
  }
  return openDetected
}

export function computeSectionSlices(
  parts: AuditedPartMesh[],
  overall: THREE.Box3,
  options: { nStations?: number; gridRes?: number; areaRulingRef?: 'none' | 'sears_haack' } = {},
): { sliceAudit: Record<string, unknown>; plotData: SlicePlotData } {
  const nStations = options.nStations ?? 32
  const gridRes = options.gridRes ?? 512
  const areaRef = options.areaRulingRef ?? 'none'
  const xMin = overall.min.x
  const xMax = overall.max.x
  const length = xMax - xMin
  const mixedParts = parts.filter(p => p.has_mixed_polarity).map(p => p.name)

  if (!Number.isFinite(length) || length <= 1e-9) {
    return {
      sliceAudit: {
        station_count: 0, length: 0, volume_est: 0, max_area: 0, max_step_jump_ratio: 0,
        open_slice_stations: [], internal_zero_gaps: [],
        ...(areaRef === 'sears_haack' ? { sears_haack: null } : {}),
        ...(mixedParts.length ? { mixed_polarity_parts: mixedParts } : {}),
      },
      plotData: { xs: [], areas: [], shAreas: null, stations: [], xMin, xMax, volume: 0, maxArea: 0, searsHaack: null },
    }
  }

  const xs: number[] = []
  const areas: number[] = []
  const openStations: number[] = []
  const stations: SliceStationSegments[] = []
  const posMask = new Uint8Array(gridRes * gridRes)
  const negMask = new Uint8Array(gridRes * gridRes)

  for (let k = 0; k < nStations; k++) {
    const xPos = xMin + ((k + 0.5) / nStations) * length
    xs.push(xPos)
    const stParts: { isNegative: boolean; segs: Float64Array }[] = []
    let yLo = Infinity, yHi = -Infinity, zLo = Infinity, zHi = -Infinity
    for (const p of parts) {
      if (p.box.min.x > xPos || p.box.max.x < xPos) continue
      const segs = sliceTrianglesAtX(p.verts, p.tris, xPos)
      if (segs.length === 0) continue
      stParts.push({ isNegative: p.is_negative, segs })
      for (let i = 0; i < segs.length; i += 2) {
        const yv = segs[i], zv = segs[i + 1]
        if (yv < yLo) yLo = yv
        if (yv > yHi) yHi = yv
        if (zv < zLo) zLo = zv
        if (zv > zHi) zHi = zv
      }
    }
    const spanY = yHi - yLo
    const spanZ = zHi - zLo
    if (!stParts.length || spanY <= 1e-12 || spanZ <= 1e-12) {
      areas.push(0)
      if (stParts.length > 0 && (spanY > 1e-12 || spanZ > 1e-12)) {
        openStations.push(roundN(xPos, 3))
      }
      stations.push({ x: xPos, area: 0, parts: stParts })
      continue
    }
    const padY = 0.02 * spanY
    const padZ = 0.02 * spanZ
    const vy0 = yLo - padY, vy1 = yHi + padY
    const vz0 = zLo - padZ, vz1 = zHi + padZ
    const dy = (vy1 - vy0) / gridRes
    const dz = (vz1 - vz0) / gridRes
    posMask.fill(0)
    negMask.fill(0)
    let stOpen = false
    for (const sp of stParts) {
      const wasOpen = scanlineEvenOddFill(sp.segs, vy0, dy, vz0, dz, gridRes, sp.isNegative ? negMask : posMask)
      if (wasOpen) stOpen = true
    }
    let netCount = 0
    for (let i = 0; i < posMask.length; i++) {
      if (posMask[i] && !negMask[i]) netCount++
    }
    const areaK = netCount * dy * dz
    areas.push(areaK)
    if (stOpen) openStations.push(roundN(xPos, 3))
    stations.push({ x: xPos, area: areaK, parts: stParts })
  }

  const xFull = [xMin, ...xs, xMax]
  const aFull = [0, ...areas, 0]
  let volume = 0
  for (let i = 0; i < xFull.length - 1; i++) {
    volume += 0.5 * (aFull[i] + aFull[i + 1]) * (xFull[i + 1] - xFull[i])
  }
  let maxArea = 0
  let maxAreaX = xMin
  for (let i = 0; i < areas.length; i++) {
    if (areas[i] > maxArea) { maxArea = areas[i]; maxAreaX = xs[i] }
  }
  let maxStepRatio = 0
  let maxStepX: number | null = null
  if (maxArea > 1e-12) {
    for (let k = 0; k < areas.length - 1; k++) {
      const step = Math.abs(areas[k + 1] - areas[k]) / maxArea
      if (step > maxStepRatio) { maxStepRatio = step; maxStepX = 0.5 * (xs[k] + xs[k + 1]) }
    }
  }
  const nzIdx = areas.map((a, i) => (a > 1e-9 ? i : -1)).filter(i => i >= 0)
  const internalZeroGaps: number[] = []
  if (nzIdx.length >= 2) {
    for (let k = nzIdx[0] + 1; k < nzIdx[nzIdx.length - 1]; k++) {
      if (areas[k] <= 1e-9) internalZeroGaps.push(roundN(xs[k], 3))
    }
  }

  let shAreas: number[] | null = null
  let shSummary: Record<string, unknown> | null = null
  if (areaRef === 'sears_haack' && length > 1e-9 && volume > 1e-12) {
    const coeff = (16 * volume) / (3 * Math.PI * length)
    shAreas = xs.map(xPos => {
      const xi = Math.max(-1, Math.min(1, (2 * (xPos - xMin)) / length - 1))
      return coeff * (1 - xi * xi) ** 1.5
    })
    let diffSq = 0, refSq = 0, peakIdx = 0, peakAbs = -1, shMax = 1e-12
    for (let i = 0; i < areas.length; i++) {
      const d = areas[i] - shAreas[i]
      diffSq += d * d
      refSq += shAreas[i] * shAreas[i]
      if (Math.abs(d) > peakAbs) { peakAbs = Math.abs(d); peakIdx = i }
      if (shAreas[i] > shMax) shMax = shAreas[i]
    }
    const l2Rel = refSq > 1e-24 ? Math.sqrt(diffSq / refSq) : 0
    shSummary = {
      sears_haack_l2_rel_err: roundN(l2Rel, 4),
      peak_dev_x: roundN(xs[peakIdx], 3),
      peak_dev_ratio: roundN((areas[peakIdx] - shAreas[peakIdx]) / shMax, 4),
      sh_max_area: roundN(shMax, 4),
      note: 'Closed-form Sears-Haack assumes A(x_max)=0; flow-through jet nozzles have finite exit streamtube area near x_max—do not over-pinch the nozzle to chase zero area.',
    }
  }

  const sliceAudit: Record<string, unknown> = {
    station_count: nStations,
    length: roundN(length, 3),
    volume_est: roundN(volume, 4),
    max_area: roundN(maxArea, 4),
    max_area_x: roundN(maxAreaX, 3),
    max_step_jump_ratio: roundN(maxStepRatio, 4),
    ...(maxStepX !== null ? { max_step_x: roundN(maxStepX, 3) } : {}),
    open_slice_stations: openStations.slice(0, 12),
    internal_zero_gaps: internalZeroGaps.slice(0, 8),
    ...(areaRef === 'sears_haack' ? { sears_haack: shSummary } : {}),
    ...(mixedParts.length ? {
      mixed_polarity_parts: mixedParts,
      mixed_polarity_hint: 'Mixed positive+negative GeomEngine parts cannot split inner/outer faces uniformly; prefer closed STACK_LOOP or separate positive nacelle + *_NEG_ONLY cutter.',
    } : {}),
  }
  return {
    sliceAudit,
    plotData: { xs, areas, shAreas, stations, xMin, xMax, volume, maxArea, searsHaack: shSummary },
  }
}

function stationRampCss(frac: number, isNegative: boolean): string {
  if (isNegative) return 'rgba(234,88,12,0.86)'
  const t = Math.max(0, Math.min(1, frac))
  if (t < 0.5) {
    const u = t * 2
    return `rgba(${Math.round(29 + u * -16)},${Math.round(78 + u * 70)},${Math.round(216 + u * -80)},0.84)`
  }
  const u = (t - 0.5) * 2
  return `rgba(${Math.round(13 + u * 207)},${Math.round(148 + u * -110)},${Math.round(136 + u * -98)},0.84)`
}

export function drawSectionSheetCanvas(
  ctx: CanvasRenderingContext2D,
  plotData: SlicePlotData,
  lengthUnit: string,
  size: number,
  provenance?: { model_label?: string; snapshot_ref?: string; snapshot_sha256?: string },
) {
  ctx.fillStyle = '#f5f7fa'
  ctx.fillRect(0, 0, size, size)
  const splitY = Math.round(size * 0.55)

  // Top panel: overlaid cross-section contours
  ctx.fillStyle = '#fafcff'
  ctx.fillRect(0, 0, size, splitY)
  ctx.strokeStyle = '#cbd5e1'
  ctx.strokeRect(0.5, 0.5, size - 1, splitY - 1)
  ctx.fillStyle = '#162333'
  ctx.font = '14px sans-serif'
  ctx.fillText('SECTION SHEET · X-STATION CROSS-SECTIONS (Y/Z)', 16, 24)

  const padL = 58, padR = 28, padT = 42, padB = 34
  const boxW = Math.max(64, size - padL - padR)
  const boxH = Math.max(64, splitY - padT - padB)
  let yLo = Infinity, yHi = -Infinity, zLo = Infinity, zHi = -Infinity
  for (const st of plotData.stations) {
    for (const sp of st.parts) {
      for (let i = 0; i < sp.segs.length; i += 2) {
        const yv = sp.segs[i], zv = sp.segs[i + 1]
        if (yv < yLo) yLo = yv; if (yv > yHi) yHi = yv
        if (zv < zLo) zLo = zv; if (zv > zHi) zHi = zv
      }
    }
  }
  if (Number.isFinite(yLo) && Number.isFinite(zLo)) {
    const cy = 0.5 * (yLo + yHi), cz = 0.5 * (zLo + zHi)
    const scale = Math.min(boxW / (Math.max(yHi - yLo, 1e-6) * 1.12), boxH / (Math.max(zHi - zLo, 1e-6) * 1.12))
    const ox = padL + boxW * 0.5, oy = padT + boxH * 0.5
    ctx.strokeStyle = 'rgba(148,163,184,0.4)'
    ctx.lineWidth = 1
    const y0Px = ox + (0 - cy) * scale, z0Px = oy - (0 - cz) * scale
    if (y0Px >= padL && y0Px <= size - padR) { ctx.beginPath(); ctx.moveTo(y0Px, padT); ctx.lineTo(y0Px, splitY - padB); ctx.stroke() }
    if (z0Px >= padT && z0Px <= splitY - padB) { ctx.beginPath(); ctx.moveTo(padL, z0Px); ctx.lineTo(size - padR, z0Px); ctx.stroke() }
    const nSt = Math.max(1, plotData.stations.length - 1)
    plotData.stations.forEach((st, idx) => {
      const frac = idx / nSt
      for (const sp of st.parts) {
        ctx.strokeStyle = stationRampCss(frac, sp.isNegative)
        ctx.beginPath()
        for (let i = 0; i < sp.segs.length; i += 4) {
          ctx.moveTo(ox + (sp.segs[i] - cy) * scale, oy - (sp.segs[i + 1] - cz) * scale)
          ctx.lineTo(ox + (sp.segs[i + 2] - cy) * scale, oy - (sp.segs[i + 3] - cz) * scale)
        }
        ctx.stroke()
      }
    })
    ctx.fillStyle = '#475569'
    ctx.font = '12px sans-serif'
    ctx.fillText(`Y: [${yLo.toFixed(2)}, ${yHi.toFixed(2)}] ${lengthUnit}   Z: [${zLo.toFixed(2)}, ${zHi.toFixed(2)}] ${lengthUnit}   (Blue=Nose → Red=Tail)`, padL, splitY - 12)
  } else {
    ctx.fillStyle = '#64748b'
    ctx.font = '12px sans-serif'
    ctx.fillText('No cross-section intersections', padL, Math.floor(splitY / 2))
  }

  if (provenance && (provenance.model_label || provenance.snapshot_ref || provenance.snapshot_sha256)) {
    const tags = [
      provenance.model_label?.slice(0, 18),
      provenance.snapshot_ref ? `ref:${provenance.snapshot_ref.slice(0, 8)}` : '',
      provenance.snapshot_sha256 ? `sha:${provenance.snapshot_sha256.slice(0, 8)}` : '',
    ].filter(Boolean)
    const stamp = tags.join(' · ')
    ctx.font = '11px monospace'
    const tw = ctx.measureText(stamp).width
    ctx.fillStyle = 'rgba(245,247,250,0.9)'
    ctx.fillRect(size - tw - 20, 8, tw + 12, 18)
    ctx.fillStyle = '#334155'
    ctx.fillText(stamp, size - tw - 14, 21)
  }

  // Bottom panel: A(x) area curve (+ optional Sears-Haack)
  ctx.fillStyle = '#ffffff'
  ctx.fillRect(0, splitY, size, size - splitY)
  ctx.strokeStyle = '#cbd5e1'
  ctx.strokeRect(0.5, splitY + 0.5, size - 1, size - splitY - 1)
  ctx.fillStyle = '#162333'
  ctx.font = '14px sans-serif'
  ctx.fillText(
    plotData.shAreas ? `AREA DISTRIBUTION A(x) vs SEARS-HAACK (${lengthUnit}²)` : `CROSS-SECTIONAL AREA DISTRIBUTION A(x) (${lengthUnit}²)`,
    16, splitY + 24,
  )

  const pL = 64, pR = 28, pT = splitY + 40, pB = size - 44
  const pw = Math.max(64, size - pL - pR), ph = Math.max(48, pB - pT)
  const spanX = Math.max(plotData.xMax - plotData.xMin, 1e-6)
  const maxA = Math.max(...plotData.areas, ...(plotData.shAreas ?? [0]), 1e-6)

  ctx.font = '11px monospace'
  for (const frac of [0, 0.25, 0.5, 0.75, 1]) {
    const gy = pB - frac * ph
    ctx.strokeStyle = '#e2e8f0'
    ctx.beginPath(); ctx.moveTo(pL, gy); ctx.lineTo(size - pR, gy); ctx.stroke()
    ctx.fillStyle = '#475569'
    ctx.fillText((maxA * frac).toPrecision(2), 8, gy + 4)
    const gx = pL + frac * pw
    ctx.beginPath(); ctx.moveTo(gx, pT); ctx.lineTo(gx, pB); ctx.stroke()
    ctx.fillText((plotData.xMin + frac * spanX).toFixed(2), gx - 14, pB + 14)
  }
  ctx.strokeStyle = '#94a3b8'
  ctx.strokeRect(pL, pT, pw, ph)

  if (plotData.xs.length > 0) {
    ctx.beginPath()
    plotData.xs.forEach((xv, i) => {
      const px = pL + ((xv - plotData.xMin) / spanX) * pw
      const py = pB - (plotData.areas[i] / maxA) * ph
      if (i === 0) ctx.moveTo(px, pB)
      ctx.lineTo(px, py)
    })
    ctx.lineTo(pL + ((plotData.xs[plotData.xs.length - 1] - plotData.xMin) / spanX) * pw, pB)
    ctx.closePath()
    ctx.fillStyle = 'rgba(59,130,246,0.19)'
    ctx.fill()

    ctx.beginPath()
    plotData.xs.forEach((xv, i) => {
      const px = pL + ((xv - plotData.xMin) / spanX) * pw
      const py = pB - (plotData.areas[i] / maxA) * ph
      if (i === 0) ctx.moveTo(px, py)
      else ctx.lineTo(px, py)
    })
    ctx.strokeStyle = '#0f172a'
    ctx.lineWidth = 2
    ctx.stroke()

    if (plotData.shAreas) {
      ctx.save()
      ctx.setLineDash([6, 4])
      ctx.beginPath()
      plotData.xs.forEach((xv, i) => {
        const px = pL + ((xv - plotData.xMin) / spanX) * pw
        const py = pB - (plotData.shAreas![i] / maxA) * ph
        if (i === 0) ctx.moveTo(px, py)
        else ctx.lineTo(px, py)
      })
      ctx.strokeStyle = '#dc2626'
      ctx.lineWidth = 2
      ctx.stroke()
      const shMeta = plotData.searsHaack
      if (shMeta && typeof shMeta.peak_dev_x === 'number' && typeof shMeta.peak_dev_ratio === 'number') {
        const pxPeak = pL + ((shMeta.peak_dev_x - plotData.xMin) / spanX) * pw
        ctx.setLineDash([3, 3])
        ctx.strokeStyle = 'rgba(220,38,38,0.65)'
        ctx.lineWidth = 1
        ctx.beginPath(); ctx.moveTo(pxPeak, pT); ctx.lineTo(pxPeak, pB); ctx.stroke()
        ctx.setLineDash([])
        const sign = shMeta.peak_dev_ratio >= 0 ? '+' : ''
        const lbl = `peak Δ=${sign}${(shMeta.peak_dev_ratio * 100).toFixed(0)}% @ x=${shMeta.peak_dev_x.toFixed(2)}`
        ctx.font = '11px monospace'
        const tw = ctx.measureText(lbl).width
        const lx = Math.max(pL + 4, Math.min(size - pR - tw - 4, pxPeak + 4))
        ctx.fillStyle = '#b91c1c'
        ctx.fillText(lbl, lx, pT + 14)
      }
      ctx.restore()
    }
  }
  ctx.fillStyle = '#162333'
  ctx.font = '12px sans-serif'
  let footer = `X (${lengthUnit}) · V_est=${plotData.volume.toFixed(3)} ${lengthUnit}³ · A_max=${plotData.maxArea.toFixed(3)} ${lengthUnit}²`
  if (plotData.searsHaack && typeof plotData.searsHaack.sears_haack_l2_rel_err === 'number') {
    footer += ` · SH L2_err=${(plotData.searsHaack.sears_haack_l2_rel_err * 100).toFixed(1)}%`
  }
  ctx.fillText(footer, pL, size - 10)
}
