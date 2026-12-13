/** Deterministic orthographic, detail 3/4, X-Ray, wireframe, & section-sheet renderer for native VSPM tessellation. */
import * as THREE from 'three'
import { decodeMesh, gridLineIndices } from '../api/mesh'
import {
  computeGeometryAudit,
  computeMeshQuality,
  computeSeamAudit,
  computeSectionSlices,
  drawSectionSheetCanvas,
  sampleTopSurface,
  type AuditedPartMesh,
  type GeometryAuditSummary,
  type PartRenderMeta,
} from './renderAuditSlice'
import { isSoftwareWebGL } from './renderPolicy'

export type { GeometryAuditSummary, PartRenderMeta }

export interface CameraSpec {
  azimuth_deg: number
  elevation_deg: number
  roll_deg?: number
}

export interface ViewAnnotations {
  length_unit: 'm' | 'ft' | 'native'
  silhouette_view?: 'top_ortho' | 'side_ortho' | 'front_ortho'
  view_preset?: 'ortho_4view' | 'detail_4view' | 'section_sheet' | 'blueprint_overlay'
  camera?: CameraSpec
  style?: 'shaded' | 'shaded_wireframe' | 'xray' | 'silhouette'
  highlight_geoms?: string[]
  exclude_geoms?: string[]
  area_ruling_ref?: 'none' | 'sears_haack'
  show_feature_lines?: boolean
  show_xsecs?: boolean
  tile?: 512 | 768 | 1024
  audit_level?: 'fast' | 'detailed'
  blueprint_ref?: string
  highlight_diff?: boolean
  cg?: [number, number, number]
  neutral_point?: [number, number, number]
  focus_geoms?: string[]
}

export interface RenderProvenance {
  snapshot_ref?: string
  model_label?: string
  snapshot_sha256?: string
}

export interface ViewFrameDescriptor {
  view_type: string
  tx: number
  ty: number
  tile_px: number
  center: [number, number, number]
  half: number
  x_axis: [number, number, number]
  y_axis: [number, number, number]
}

export interface RenderFrameBounds {
  min: [number | null, number | null, number | null]
  max: [number | null, number | null, number | null]
  mode?: 'exact' | 'union'
}

export interface RenderExtraOptions {
  partMeta?: PartRenderMeta[]
  frameBounds?: RenderFrameBounds
  alphaBg?: boolean
}

const PALETTE = ['#527f9c', '#ad684d', '#62865a', '#8669a6', '#aa872f', '#487f80', '#b55d78', '#5c6f82', '#3d8b6e', '#8c6d46']
const HIGHLIGHT_PALETTE = ['#e11d48', '#ea580c', '#d97706', '#059669', '#2563eb', '#7c3aed']

interface ViewDef {
  view_type: string
  name: string
  dir: [number, number, number]
  up: [number, number, number]
  roll?: number
}

function cameraFromAngles(azimuthDeg: number, elevationDeg: number, rollDeg = 0): { dir: [number, number, number]; up: [number, number, number]; roll: number } {
  const az = (azimuthDeg * Math.PI) / 180
  const el = (elevationDeg * Math.PI) / 180
  const ce = Math.cos(el)
  return {
    dir: [-ce * Math.cos(az), ce * Math.sin(az), Math.sin(el)],
    up: Math.abs(elevationDeg) > 89 ? [-1, 0, 0] : [0, 0, 1],
    roll: rollDeg,
  }
}

const ORTHO_VIEWS: ViewDef[] = [
  { view_type: 'top_ortho', name: 'TOP · X/Y · nose −X up', dir: [0, 0, 1], up: [-1, 0, 0] },
  { view_type: 'side_ortho', name: 'SIDE · X/Z', dir: [0, -1, 0], up: [0, 0, 1] },
  { view_type: 'front_ortho', name: 'FRONT · Y/Z', dir: [-1, 0, 0], up: [0, 0, 1] },
  { view_type: 'isometric', name: 'ISOMETRIC', dir: [1, -1, 1], up: [0, 0, 1] },
]

const DETAIL_VIEWS: ViewDef[] = [
  { view_type: 'front_34', name: 'FRONT 3/4 · az −35° el 18°', ...cameraFromAngles(-35, 18) },
  { view_type: 'rear_34', name: 'REAR 3/4 · az 145° el 20°', ...cameraFromAngles(145, 20) },
  { view_type: 'belly_34', name: 'BELLY 3/4 · az −40° el −25°', ...cameraFromAngles(-40, -25) },
  { view_type: 'front_ortho', name: 'FRONT · Y/Z', dir: [-1, 0, 0], up: [0, 0, 1] },
]

function matchPartSelector(part: { name: string; sets: string[] }, wanted: Set<string>): boolean {
  if (wanted.has(part.name.toLowerCase())) return true
  return part.sets.some(s => wanted.has(s.trim().toLowerCase()))
}

let sharedRenderer: THREE.WebGLRenderer | undefined
let sharedSoftware = false
let releaseTimer: ReturnType<typeof setTimeout> | undefined

function engineeringRenderer(): THREE.WebGLRenderer {
  clearTimeout(releaseTimer)
  if (sharedRenderer) return sharedRenderer
  sharedSoftware = isSoftwareWebGL()
  const renderer = new THREE.WebGLRenderer({
    alpha: true,
    antialias: !sharedSoftware,
    preserveDrawingBuffer: true,
    powerPreference: sharedSoftware ? 'low-power' : 'high-performance',
  })
  renderer.setPixelRatio(1)
  renderer.domElement.addEventListener('webglcontextlost', () => {
    if (sharedRenderer === renderer) sharedRenderer = undefined
    renderer.dispose()
  }, { once: true })
  sharedRenderer = renderer
  return renderer
}

function releaseEngineeringRenderer() {
  clearTimeout(releaseTimer)
  releaseTimer = setTimeout(() => {
    sharedRenderer?.dispose()
    sharedRenderer?.forceContextLoss()
    sharedRenderer = undefined
  }, 60_000)
}

export async function renderEngineeringViews(
  buffers: ArrayBuffer[],
  annotations: ViewAnnotations,
  tile = 512,
  controls: { geometry_id?: string; segments: [number, number, number][] }[] = [],
  baseBuffers: ArrayBuffer[] = [],
  partNames: string[] = [],
  provenance?: RenderProvenance,
  partTypes: string[] = [],
  extra: RenderExtraOptions = {},
) {
  const silhouette = annotations.silhouette_view
  const viewPreset = annotations.view_preset ?? 'ortho_4view'
  const cameraSpec = annotations.camera
  const style = silhouette ? 'silhouette' : (annotations.style ?? 'shaded')
  const areaRulingRef = annotations.area_ruling_ref ?? 'none'
  const auditLevel = annotations.audit_level ?? 'fast'
  const alphaBg = Boolean(extra.alphaBg)
  const showFeatureLines = annotations.show_feature_lines ?? (style !== 'silhouette')
  const showXsecs = annotations.show_xsecs ?? (style === 'shaded_wireframe')

  let views: ViewDef[]
  let isSingleView = false
  if (silhouette) {
    views = [ORTHO_VIEWS[{ top_ortho: 0, side_ortho: 1, front_ortho: 2 }[silhouette]]]
    isSingleView = true
  } else if (cameraSpec) {
    const cam = cameraFromAngles(cameraSpec.azimuth_deg, cameraSpec.elevation_deg, cameraSpec.roll_deg ?? 0)
    views = [{
      view_type: 'custom_camera',
      name: `CAMERA · az ${Math.round(cameraSpec.azimuth_deg)}° el ${Math.round(cameraSpec.elevation_deg)}°`,
      ...cam,
    }]
    isSingleView = true
  } else if (viewPreset === 'detail_4view') {
    views = DETAIL_VIEWS
  } else if (viewPreset === 'section_sheet') {
    views = []
    isSingleView = true
  } else {
    views = ORTHO_VIEWS
  }

  const renderWarnings: string[] = []
  let effTile = tile
  if (!Number.isInteger(effTile) || effTile < 256 || effTile > 1024) throw new Error('View tile must be 256–1024 pixels')
  if (!isSingleView && effTile > 768) {
    renderWarnings.push(`Clamped 2x2 grid tile from ${effTile} to 768 px to stay within 1536x1536 budget.`)
    effTile = 768
  }

  // Filter exclude_geoms (part name OR OpenVSP Set name) BEFORE bounds, rendering, and audits.
  const allMeta: PartRenderMeta[] = buffers.map((_, idx) => {
    const m = extra.partMeta?.[idx]
    return {
      geom_id: m?.geom_id,
      name: (m?.name || partNames[idx] || '').trim() || `Part ${idx + 1}`,
      type: m?.type || partTypes[idx] || undefined,
      parent_id: m?.parent_id,
      sets: m?.sets ?? [],
      is_negative: Boolean(m?.is_negative),
      has_mixed_polarity: Boolean(m?.has_mixed_polarity),
    }
  })

  let activeIndices = buffers.map((_, idx) => idx)
  if (Array.isArray(annotations.exclude_geoms) && annotations.exclude_geoms.length > 0) {
    const exclTokens = annotations.exclude_geoms.map(n => n.trim().toLowerCase()).filter(Boolean)
    const exclSet = new Set(exclTokens)
    const matchedTokens = new Set<string>()
    activeIndices = []
    for (let idx = 0; idx < allMeta.length; idx++) {
      const m = allMeta[idx]
      const hitName = exclSet.has(m.name.toLowerCase())
      const hitSets = (m.sets ?? []).map(s => s.trim().toLowerCase()).filter(s => exclSet.has(s))
      if (hitName || hitSets.length > 0) {
        if (hitName) matchedTokens.add(m.name.toLowerCase())
        for (const hs of hitSets) matchedTokens.add(hs)
      } else {
        activeIndices.push(idx)
      }
    }
    const unmatched = exclTokens.filter(t => !matchedTokens.has(t))
    if (unmatched.length > 0) {
      renderWarnings.push(`exclude_geoms matched no geometry or set: ${unmatched.join(', ')}.`)
    }
    if (activeIndices.length === 0) {
      throw new Error('All geometries were excluded by exclude_geoms; nothing remains to render.')
    }
  }

  const activeGeomIds = new Set(activeIndices.map(i => allMeta[i].geom_id).filter(Boolean) as string[])
  const activeControls = activeGeomIds.size > 0
    ? controls.filter(c => !c.geometry_id || activeGeomIds.has(c.geometry_id))
    : controls

  // Decode VSPM meshes once to build AuditedPartMesh records (shared by WebGL, section_sheet & detailed audits).
  let totalVertices = 0
  const decodedActive = activeIndices.map(origIdx => ({
    origIdx,
    meta: allMeta[origIdx],
    decoded: decodeMesh(buffers[origIdx]),
  }))

  const auditedParts: AuditedPartMesh[] = decodedActive.map(({ meta, decoded }) => {
    const box = new THREE.Box3()
    const surfaceBoxes: THREE.Box3[] = []
    let vLen = 0
    let iLen = 0
    for (const surf of decoded) {
      if (!surf.positions.length) continue
      const nVerts = surf.positions.length / 3
      totalVertices += nVerts
      if (totalVertices > 500_000 || !surf.positions.every(Number.isFinite) || !surf.normals.every(Number.isFinite) || surf.indices.some(i => i >= nVerts)) {
        throw new Error('Invalid or oversized native view mesh')
      }
      vLen += surf.positions.length
      iLen += surf.indices.length || nVerts
    }
    const verts = new Float32Array(vLen)
    const tris = new Uint32Array(iLen)
    let vOff = 0
    let iOff = 0
    for (const surf of decoded) {
      if (!surf.positions.length) continue
      const nVerts = surf.positions.length / 3
      const baseV = vOff / 3
      verts.set(surf.positions, vOff)
      vOff += surf.positions.length
      const sBox = new THREE.Box3()
      for (let k = 0; k < surf.positions.length; k += 3) {
        sBox.expandByPoint(new THREE.Vector3(surf.positions[k], surf.positions[k + 1], surf.positions[k + 2]))
      }
      if (!sBox.isEmpty()) {
        surfaceBoxes.push(sBox)
        box.union(sBox)
      }
      if (surf.indices.length) {
        for (let k = 0; k < surf.indices.length; k++) tris[iOff++] = surf.indices[k] + baseV
      } else {
        for (let k = 0; k < nVerts; k++) tris[iOff++] = k + baseV
      }
    }
    return {
      geom_id: meta.geom_id,
      name: meta.name,
      type: meta.type,
      parent_id: meta.parent_id,
      sets: meta.sets ?? [],
      is_negative: Boolean(meta.is_negative),
      has_mixed_polarity: Boolean(meta.has_mixed_polarity),
      box,
      surfaceBoxes,
      verts,
      tris,
    }
  })

  const bounds = new THREE.Box3()
  for (const p of auditedParts) if (!p.box.isEmpty()) bounds.union(p.box)
  if (bounds.isEmpty()) throw new Error('No finite geometry to render')

  const geometry_audit = computeGeometryAudit(auditedParts, bounds)
  if (!isSingleView && viewPreset === 'ortho_4view') {
    geometry_audit.top_surface = sampleTopSurface(auditedParts, bounds)
  }
  let seam_audit: ReturnType<typeof computeSeamAudit> | undefined
  let mesh_quality: ReturnType<typeof computeMeshQuality> | undefined
  let slice_audit: Record<string, unknown> | undefined
  let slicePlotData: ReturnType<typeof computeSectionSlices>['plotData'] | undefined

  if (auditLevel === 'detailed' || viewPreset === 'section_sheet') {
    const sliced = computeSectionSlices(auditedParts, bounds, { nStations: 32, gridRes: 512, areaRulingRef })
    slice_audit = sliced.sliceAudit
    slicePlotData = sliced.plotData
  }
  if (auditLevel === 'detailed') {
    mesh_quality = computeMeshQuality(auditedParts)
  }
  if (auditLevel === 'detailed' || (auditedParts.length > 1 && auditedParts.length <= 16)) {
    seam_audit = computeSeamAudit(auditedParts, bounds)
  }

  // Section-sheet fast path (pure Canvas2D, zero WebGL context needed!)
  if (viewPreset === 'section_sheet') {
    const output = document.createElement('canvas')
    output.width = output.height = effTile
    const ctx = output.getContext('2d')
    if (!ctx) throw new Error('Engineering view canvas unavailable')
    drawSectionSheetCanvas(ctx, slicePlotData!, annotations.length_unit, effTile, provenance)
    const blob = await new Promise<Blob>((resolve, reject) =>
      output.toBlob(value => (value ? resolve(value) : reject(new Error('PNG encoding failed'))), 'image/png'),
    )
    const extent = bounds.getSize(new THREE.Vector3())
    const half = Math.max(extent.length() / 2, 1e-6) * 1.22
    const raw = (2 * half) / 8, magnitude = 10 ** Math.floor(Math.log10(raw))
    const spacing = [1, 2, 5, 10].find(value => value * magnitude >= raw)! * magnitude
    return {
      bytes: new Uint8Array(await blob.arrayBuffer()),
      width: effTile,
      height: effTile,
      bounds: { min: bounds.min.toArray(), max: bounds.max.toArray() },
      grid_spacing: spacing,
      length_unit: annotations.length_unit,
      view_frames: [] as ViewFrameDescriptor[],
      geometry_audit,
      ...(seam_audit ? { seam_audit } : {}),
      ...(mesh_quality ? { mesh_quality } : {}),
      ...(slice_audit ? { slice_audit } : {}),
      render_warnings: renderWarnings,
    }
  }

  // Highlight set for X-Ray opaque interior highlighting
  const highlightSet = new Set<number>()
  if (Array.isArray(annotations.highlight_geoms) && annotations.highlight_geoms.length > 0) {
    const hiWanted = new Set(annotations.highlight_geoms.map(n => n.trim().toLowerCase()).filter(Boolean))
    auditedParts.forEach((p, idx) => {
      if (matchPartSelector(p, hiWanted)) {
        highlightSet.add(idx)
      }
    })
    if (highlightSet.size === 0) {
      renderWarnings.push(`highlight_geoms matched no active geometry (${annotations.highlight_geoms.join(', ')}).`)
    }
  }

  const renderer = engineeringRenderer()
  const scene = new THREE.Scene()
  scene.background = alphaBg ? null : new THREE.Color(style === 'silhouette' ? '#ffffff' : '#f5f7fa')
  scene.add(new THREE.HemisphereLight(0xffffff, 0x64748b, 2.8))
  const light = new THREE.DirectionalLight(0xffffff, 2)
  light.position.set(2, -3, 5)
  scene.add(light)

  let hiColorSlot = 0
  const materials: THREE.Material[] = auditedParts.map((_, idx) => {
    if (style === 'silhouette') {
      return new THREE.MeshBasicMaterial({ color: '#000000', side: THREE.DoubleSide })
    }
    if (style === 'xray') {
      if (highlightSet.has(idx)) {
        const col = HIGHLIGHT_PALETTE[hiColorSlot++ % HIGHLIGHT_PALETTE.length]
        return sharedSoftware
          ? new THREE.MeshLambertMaterial({ color: col, side: THREE.DoubleSide, depthTest: true, depthWrite: true, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 })
          : new THREE.MeshStandardMaterial({ color: col, side: THREE.DoubleSide, roughness: 0.65, depthTest: true, depthWrite: true, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 })
      }
      return sharedSoftware
        ? new THREE.MeshLambertMaterial({ color: PALETTE[idx % PALETTE.length], side: THREE.DoubleSide, transparent: true, opacity: 0.32, depthTest: true, depthWrite: false })
        : new THREE.MeshStandardMaterial({ color: PALETTE[idx % PALETTE.length], side: THREE.DoubleSide, roughness: 0.8, transparent: true, opacity: 0.32, depthTest: true, depthWrite: false })
    }
    return sharedSoftware
      ? new THREE.MeshLambertMaterial({ color: PALETTE[idx % PALETTE.length], side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 })
      : new THREE.MeshStandardMaterial({ color: PALETTE[idx % PALETTE.length], side: THREE.DoubleSide, roughness: 0.8, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1 })
  })
  const baseMaterial = new THREE.MeshBasicMaterial({ color: '#79838d', wireframe: true, transparent: true, opacity: 0.28, depthWrite: false })
  const controlMaterial = new THREE.LineBasicMaterial({ color: '#e87916', depthTest: false })
  const featureMaterial = new THREE.LineBasicMaterial({
    color: style === 'shaded_wireframe' ? '#0f172a' : '#1e293b',
    transparent: true,
    opacity: style === 'shaded_wireframe' ? 0.9 : 0.55,
    depthTest: style !== 'xray',
  })
  const xsecMaterial = new THREE.LineBasicMaterial({
    color: '#334155',
    transparent: true,
    opacity: 0.48,
    depthTest: style !== 'xray',
  })
  const geometries: THREE.BufferGeometry[] = []

  try {
    for (let idx = 0; idx < decodedActive.length; idx++) {
      const { decoded } = decodedActive[idx]
      const isHi = highlightSet.has(idx)
      for (const surface of decoded) {
        if (!surface.positions.length) continue
        const geometry = new THREE.BufferGeometry()
        geometries.push(geometry)
        geometry.setAttribute('position', new THREE.BufferAttribute(surface.positions, 3))
        geometry.setAttribute('normal', new THREE.BufferAttribute(surface.normals, 3))
        if (surface.indices.length) geometry.setIndex(new THREE.BufferAttribute(surface.indices, 1))
        const mesh = new THREE.Mesh(geometry, materials[idx])
        if (style === 'xray') mesh.renderOrder = isHi ? 0 : 2
        scene.add(mesh)

        if (showXsecs && style !== 'silhouette') {
          const lineIdx = gridLineIndices(surface.nu, surface.nw)
          if (lineIdx.length > 0) {
            const xGeo = new THREE.BufferGeometry()
            geometries.push(xGeo)
            xGeo.setAttribute('position', new THREE.BufferAttribute(surface.positions, 3))
            xGeo.setIndex(new THREE.BufferAttribute(lineIdx, 1))
            const xLines = new THREE.LineSegments(xGeo, xsecMaterial)
            xLines.renderOrder = 4
            scene.add(xLines)
          }
        }
      }
      if (showFeatureLines && style !== 'silhouette' && decoded.features && decoded.features.length >= 6) {
        const fGeo = new THREE.BufferGeometry()
        geometries.push(fGeo)
        fGeo.setAttribute('position', new THREE.BufferAttribute(decoded.features, 3))
        const fLines = new THREE.LineSegments(fGeo, featureMaterial)
        fLines.renderOrder = 5
        scene.add(fLines)
      }
    }

    for (const buffer of baseBuffers) {
      for (const surface of decodeMesh(buffer)) {
        if (!surface.positions.length) continue
        const geometry = new THREE.BufferGeometry()
        geometries.push(geometry)
        geometry.setAttribute('position', new THREE.BufferAttribute(surface.positions, 3))
        geometry.setAttribute('normal', new THREE.BufferAttribute(surface.normals, 3))
        if (surface.indices.length) geometry.setIndex(new THREE.BufferAttribute(surface.indices, 1))
        const mesh = new THREE.Mesh(geometry, baseMaterial)
        scene.add(mesh)
        bounds.expandByObject(mesh)
      }
    }

    // Framing: explicit frameBounds (P2-C exact or union) > focus_geoms > overall bounds
    let framingBounds = bounds
    const rawFb = extra.frameBounds
    let usedFb = false
    if (rawFb && Array.isArray(rawFb.min) && rawFb.min.length === 3 && Array.isArray(rawFb.max) && rawFb.max.length === 3) {
      if (rawFb.mode === 'union') {
        const uMin = bounds.min.clone()
        const uMax = bounds.max.clone()
        let anyAxis = false
        for (let ax = 0; ax < 3; ax++) {
          const lo = rawFb.min[ax]
          const hi = rawFb.max[ax]
          if (typeof lo === 'number' && typeof hi === 'number' && Number.isFinite(lo) && Number.isFinite(hi) && lo <= hi) {
            uMin.setComponent(ax, Math.min(uMin.getComponent(ax), lo))
            uMax.setComponent(ax, Math.max(uMax.getComponent(ax), hi))
            anyAxis = true
          }
        }
        if (anyAxis && uMax.distanceTo(uMin) > 1e-9) {
          framingBounds = new THREE.Box3(uMin, uMax)
          usedFb = true
        }
      } else {
        const [minX, minY, minZ] = rawFb.min
        const [maxX, maxY, maxZ] = rawFb.max
        if (
          typeof minX === 'number' && typeof minY === 'number' && typeof minZ === 'number'
          && typeof maxX === 'number' && typeof maxY === 'number' && typeof maxZ === 'number'
          && Number.isFinite(minX) && Number.isFinite(minY) && Number.isFinite(minZ)
          && Number.isFinite(maxX) && Number.isFinite(maxY) && Number.isFinite(maxZ)
          && minX <= maxX && minY <= maxY && minZ <= maxZ
          && Math.hypot(maxX - minX, maxY - minY, maxZ - minZ) > 1e-9
        ) {
          framingBounds = new THREE.Box3(
            new THREE.Vector3(minX, minY, minZ),
            new THREE.Vector3(maxX, maxY, maxZ),
          )
          usedFb = true
        }
      }
    }
    if (!usedFb && Array.isArray(annotations.focus_geoms) && annotations.focus_geoms.length > 0) {
      const wanted = new Set(annotations.focus_geoms.map(n => n.trim().toLowerCase()).filter(Boolean))
      const focused = new THREE.Box3()
      for (const p of auditedParts) {
        if (!p.box.isEmpty() && matchPartSelector(p, wanted)) focused.union(p.box)
      }
      if (!focused.isEmpty()) {
        framingBounds = focused
      } else if (wanted.size > 0) {
        renderWarnings.push(`focus_geoms matched no geometry (${annotations.focus_geoms.join(', ')}); framed full model instead.`)
      }
    }

    let controlPoints = 0
    for (const control of (style === 'silhouette' || alphaBg) ? [] : activeControls) {
      const points = control.segments.flat()
      controlPoints += control.segments.length
      if (controlPoints > 100000 || control.segments.length % 2 || !points.every(Number.isFinite)) throw new Error('Invalid native control outlines')
      const geometry = new THREE.BufferGeometry()
      geometries.push(geometry)
      geometry.setAttribute('position', new THREE.Float32BufferAttribute(points, 3))
      const lines = new THREE.LineSegments(geometry, controlMaterial)
      lines.renderOrder = 10
      scene.add(lines)
    }

    const center = framingBounds.getCenter(new THREE.Vector3())
    const extent = framingBounds.getSize(new THREE.Vector3())
    const radius = extent.length() / 2
    const sceneRadius = bounds.getSize(new THREE.Vector3()).length() / 2
    if (!Number.isFinite(radius) || radius <= 0 || !Number.isFinite(sceneRadius) || sceneRadius <= 0) throw new Error('No finite geometry to render')
    const camRadius = Math.max(radius, sceneRadius)

    const output = document.createElement('canvas')
    output.width = output.height = isSingleView ? effTile : effTile * 2
    const ctx = output.getContext('2d')
    if (!ctx) throw new Error('Engineering view canvas unavailable')
    if (alphaBg) ctx.clearRect(0, 0, output.width, output.height)
    renderer.setSize(effTile, effTile, false)
    renderer.setClearColor(0x000000, alphaBg ? 0 : 1)

    const half = radius * 1.22
    const camera = new THREE.OrthographicCamera(-half, half, half, -half, camRadius / 100, camRadius * 20)
    const raw = (2 * half) / 8, magnitude = 10 ** Math.floor(Math.log10(raw))
    const spacing = [1, 2, 5, 10].find(value => value * magnitude >= raw)! * magnitude
    const gridPixels = (spacing / (2 * half)) * effTile
    const view_frames: ViewFrameDescriptor[] = []
    const stampTileIndex = isSingleView ? 0 : 1

    for (const [index, view] of views.entries()) {
      const x = (index % 2) * effTile, y = Math.floor(index / 2) * effTile
      const dirVec = new THREE.Vector3(...view.dir).normalize()
      const upVec = new THREE.Vector3(...view.up).normalize()
      if (view.roll) {
        upVec.applyAxisAngle(dirVec, (view.roll * Math.PI) / 180)
      }
      camera.up.copy(upVec)
      camera.position.copy(center).addScaledVector(dirVec, camRadius * 5)
      camera.lookAt(center)
      camera.updateMatrixWorld()
      renderer.clear()
      renderer.render(scene, camera)
      ctx.drawImage(renderer.domElement, x, y)

      const xAxis = new THREE.Vector3().setFromMatrixColumn(camera.matrixWorld, 0).normalize()
      const yAxis = new THREE.Vector3().setFromMatrixColumn(camera.matrixWorld, 1).normalize()
      view_frames.push({
        view_type: view.view_type,
        tx: x,
        ty: y,
        tile_px: effTile,
        center: [center.x, center.y, center.z],
        half,
        x_axis: [xAxis.x, xAxis.y, xAxis.z],
        y_axis: [yAxis.x, yAxis.y, yAxis.z],
      })

      if (style === 'silhouette' || alphaBg) continue
      ctx.save()
      ctx.beginPath(); ctx.rect(x, y, effTile, effTile); ctx.clip()
      ctx.strokeStyle = 'rgba(90,110,130,.18)'
      ctx.lineWidth = 1
      for (let offset = (effTile / 2) % gridPixels; offset < effTile; offset += gridPixels) {
        ctx.beginPath(); ctx.moveTo(x + offset, y); ctx.lineTo(x + offset, y + effTile); ctx.stroke()
        ctx.beginPath(); ctx.moveTo(x, y + offset); ctx.lineTo(x + effTile, y + offset); ctx.stroke()
      }
      ctx.font = '14px sans-serif'; ctx.fillStyle = '#162333'
      ctx.fillText(view.name, x + 16, y + 24)
      ctx.font = '12px sans-serif'
      ctx.fillText(`grid ${spacing.toPrecision(3)} ${annotations.length_unit}`, x + 16, y + effTile - 16)
      let annotationRow = 0
      for (const [label, point, color] of [['CG', annotations.cg, '#ca3c28'], ['NP', annotations.neutral_point, '#7c3aed']] as const) {
        if (!point) continue
        if (point.length !== 3 || !point.every(Number.isFinite)) throw new Error('View annotation must have three finite native coordinates')
        const projected = new THREE.Vector3(...point).project(camera)
        const px = x + ((projected.x + 1) * effTile) / 2, py = y + ((1 - projected.y) * effTile) / 2
        ctx.fillStyle = color
        ctx.beginPath(); ctx.arc(px, py, 5, 0, 2 * Math.PI); ctx.fill()
        const lx = x + effTile - 108, ly = y + 48 + annotationRow++ * 22
        ctx.strokeStyle = color
        ctx.beginPath(); ctx.moveTo(px, py); ctx.lineTo(lx - 6, ly - 4); ctx.stroke()
        ctx.fillStyle = '#f5f7fa'; ctx.fillRect(lx - 4, ly - 14, 108, 20)
        ctx.fillStyle = color; ctx.fillText(`${label} (provided)`, lx, ly)
      }
      const ox = x + effTile - 70, oy = y + effTile - 65
      for (const [label, axis, color] of [['+X', [1, 0, 0], '#b93a36'], ['+Y', [0, 1, 0], '#39713c'], ['+Z', [0, 0, 1], '#295ea4']] as const) {
        const direction = new THREE.Vector3(...axis).transformDirection(camera.matrixWorldInverse)
        const dx = direction.x * 32, dy = -direction.y * 32
        ctx.strokeStyle = color; ctx.fillStyle = color
        if (Math.hypot(dx, dy) < 2) {
          ctx.beginPath(); ctx.arc(ox, oy, 4, 0, Math.PI * 2); ctx.stroke()
          ctx.fillText(`${label} ${direction.z < 0 ? '⊗' : '⊙'}`, ox + 8, oy + 14)
        } else {
          const angle = Math.atan2(dy, dx)
          ctx.beginPath(); ctx.moveTo(ox, oy); ctx.lineTo(ox + dx, oy + dy)
          ctx.moveTo(ox + dx - 7 * Math.cos(angle - 0.5), oy + dy - 7 * Math.sin(angle - 0.5)); ctx.lineTo(ox + dx, oy + dy)
          ctx.lineTo(ox + dx - 7 * Math.cos(angle + 0.5), oy + dy - 7 * Math.sin(angle + 0.5)); ctx.stroke()
          ctx.fillText(label, ox + dx + 4, oy + dy - 4)
        }
      }
      let legendHiSlot = 0
      for (let part = 0; part < Math.min(auditedParts.length, 12); part++) {
        const pName = auditedParts[part].name
        const isHi = style === 'xray' && highlightSet.has(part)
        ctx.fillStyle = isHi ? HIGHLIGHT_PALETTE[legendHiSlot++ % HIGHLIGHT_PALETTE.length] : PALETTE[part % PALETTE.length]
        ctx.fillRect(x + 16, y + 44 + part * 16, 10, 10)
        const baseLabel = pName.length > 22 ? `${pName.slice(0, 21)}…` : pName
        ctx.fillStyle = '#162333'; ctx.fillText(isHi ? `★ ${baseLabel}` : baseLabel, x + 32, y + 53 + part * 16)
      }
      if (baseBuffers.length) { ctx.fillStyle = '#536171'; ctx.fillText('Base: gray wireframe · Candidate: solid', x + 16, y + effTile - 34) }
      if (index === stampTileIndex && provenance && (provenance.model_label || provenance.snapshot_ref || provenance.snapshot_sha256)) {
        const tagParts: string[] = []
        if (provenance.model_label) tagParts.push(provenance.model_label.slice(0, 18))
        if (provenance.snapshot_ref) tagParts.push(`ref:${provenance.snapshot_ref.slice(0, 8)}`)
        if (provenance.snapshot_sha256) tagParts.push(`sha:${provenance.snapshot_sha256.slice(0, 8)}`)
        let stamp = tagParts.join(' · ')
        ctx.font = '11px monospace'
        const maxStampWidth = Math.max(80, effTile - 124)
        while (stamp.length > 8 && ctx.measureText(stamp).width > maxStampWidth) {
          stamp = `${stamp.slice(0, -2)}…`
        }
        const tw = Math.min(ctx.measureText(stamp).width, maxStampWidth)
        ctx.fillStyle = 'rgba(245,247,250,0.88)'
        ctx.fillRect(x + effTile - tw - 18, y + 8, tw + 12, 18)
        ctx.fillStyle = '#334155'
        ctx.fillText(stamp, x + effTile - tw - 12, y + 21, maxStampWidth)
      }
      ctx.restore()
      ctx.strokeStyle = '#cbd5e1'; ctx.strokeRect(x + 0.5, y + 0.5, effTile - 1, effTile - 1)
    }
    const blob = await new Promise<Blob>((resolve, reject) => output.toBlob(value => value ? resolve(value) : reject(new Error('PNG encoding failed')), 'image/png'))
    return {
      bytes: new Uint8Array(await blob.arrayBuffer()),
      width: output.width,
      height: output.height,
      bounds: { min: bounds.min.toArray(), max: bounds.max.toArray() },
      grid_spacing: spacing,
      length_unit: annotations.length_unit,
      view_frames,
      geometry_audit,
      ...(seam_audit ? { seam_audit } : {}),
      ...(mesh_quality ? { mesh_quality } : {}),
      ...(slice_audit ? { slice_audit } : {}),
      render_warnings: renderWarnings,
      ...(silhouette ? { view_type: silhouette } : {}),
    }
  } finally {
    for (const geometry of geometries) geometry.dispose()
    for (const material of materials) material.dispose()
    controlMaterial.dispose()
    featureMaterial.dispose()
    xsecMaterial.dispose()
    baseMaterial.dispose()
    releaseEngineeringRenderer()
  }
}
