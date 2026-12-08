/** Deterministic orthographic engineering views of native VSPM tessellation. */
import * as THREE from 'three'
import { decodeMesh } from '../api/mesh'
import { isSoftwareWebGL } from './renderPolicy'

export interface ViewAnnotations {
  length_unit: 'm' | 'ft' | 'native'
  silhouette_view?: 'top_ortho' | 'side_ortho' | 'front_ortho'
  cg?: [number, number, number]
  neutral_point?: [number, number, number]
  focus_geoms?: string[]
}

export interface RenderProvenance {
  snapshot_ref?: string
  model_label?: string
  snapshot_sha256?: string
}

export interface GeometryAuditSummary {
  part_count: number
  part_names: string[]
  overall_bounds: { min: [number, number, number]; max: [number, number, number] }
  detached_parts: { name: string; min_gap_m: number; nearest: string }[]
  asymmetry_warnings: { name: string; y_center: number; side: '+Y' | '-Y'; hint: string }[]
  envelope_overhangs: { name: string; aft_overhang: number; fwd_overhang: number }[]
  width_ratios: Record<string, number>
  part_bounds: { name: string; x: [number, number]; y: [number, number]; z: [number, number] }[]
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

function computeGeometryAudit(
  partBoxes: { name: string; type?: string; box: THREE.Box3; surfaceBoxes: THREE.Box3[] }[],
  overall: THREE.Box3,
): GeometryAuditSummary {
  const valid = partBoxes.filter(p => !p.box.isEmpty())
  const detached_parts: GeometryAuditSummary['detached_parts'] = []
  const asymmetry_warnings: GeometryAuditSummary['asymmetry_warnings'] = []
  const envelope_overhangs: GeometryAuditSummary['envelope_overhangs'] = []
  const width_ratios: Record<string, number> = {}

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
      if (bestGap > 0.05) {
        detached_parts.push({ name: p.name, min_gap_m: roundN(bestGap, 3), nearest })
      }
    }
    const yMin = p.box.min.y
    const yMax = p.box.max.y
    const yCenter = (yMin + yMax) / 2
    // Strictly one-sided off-center part: check whether a counterpart mirrors it strictly on the opposite side of Y=0.
    if (Math.abs(yCenter) > 0.05 && (yMin > 0.02 || yMax < -0.02)) {
      const hasMirror = valid.some((o, j) => {
        if (j === i) return false
        const oYc = (o.box.min.y + o.box.max.y) / 2
        const onOppositeSide = yCenter > 0
          ? (o.box.max.y < 0.02 && oYc < -0.05)
          : (o.box.min.y > -0.02 && oYc > 0.05)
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

  // Primary centerline fuselage for overhang & width-ratio checks (never pick a Wing on flying-wing / BWB configs)
  const centerlineParts = valid.filter(p => p.surfaceBoxes.some(s => s.min.y <= 0.05 && s.max.y >= -0.05))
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
      if (aft > 0.15 || fwd > 0.15) {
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
    part_names: valid.map(p => p.name).slice(0, 16),
    overall_bounds: {
      min: [roundN(overall.min.x, 3), roundN(overall.min.y, 3), roundN(overall.min.z, 3)],
      max: [roundN(overall.max.x, 3), roundN(overall.max.y, 3), roundN(overall.max.z, 3)],
    },
    detached_parts: detached_parts.slice(0, 8),
    asymmetry_warnings: asymmetry_warnings.slice(0, 8),
    envelope_overhangs: envelope_overhangs.slice(0, 8),
    width_ratios,
    part_bounds: valid.slice(0, 12).map(p => ({
      name: p.name,
      x: [roundN(p.box.min.x, 2), roundN(p.box.max.x, 2)],
      y: [roundN(p.box.min.y, 2), roundN(p.box.max.y, 2)],
      z: [roundN(p.box.min.z, 2), roundN(p.box.max.z, 2)],
    })),
  }
}

let sharedRenderer: THREE.WebGLRenderer | undefined
let sharedSoftware = false
let releaseTimer: ReturnType<typeof setTimeout> | undefined

function engineeringRenderer(): THREE.WebGLRenderer {
  clearTimeout(releaseTimer)
  if (sharedRenderer) return sharedRenderer
  sharedSoftware = isSoftwareWebGL()
  const renderer = new THREE.WebGLRenderer({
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

export async function renderEngineeringViews(buffers: ArrayBuffer[], annotations: ViewAnnotations, tile = 512,
  controls: { segments: [number,number,number][] }[] = [], baseBuffers: ArrayBuffer[] = [], partNames: string[] = [],
  provenance?: RenderProvenance, partTypes: string[] = []) {
  if (!Number.isInteger(tile) || tile < 256 || tile > 1024) throw new Error('View tile must be 256–1024 pixels')
  const renderer = engineeringRenderer()
  const scene = new THREE.Scene()
  const silhouette = annotations.silhouette_view
  scene.background = new THREE.Color(silhouette ? '#ffffff' : '#f5f7fa')
  scene.add(new THREE.HemisphereLight(0xffffff, 0x64748b, 2.8))
  const light = new THREE.DirectionalLight(0xffffff, 2)
  light.position.set(2, -3, 5)
  scene.add(light)
  const palette = ['#527f9c', '#ad684d', '#62865a', '#8669a6', '#aa872f', '#487f80', '#b55d78', '#5c6f82', '#3d8b6e', '#8c6d46']
  const materials = buffers.map((_, index) => silhouette
    ? new THREE.MeshBasicMaterial({ color: '#000000', side: THREE.DoubleSide })
    : sharedSoftware
    ? new THREE.MeshLambertMaterial({ color: palette[index % palette.length], side: THREE.DoubleSide })
    : new THREE.MeshStandardMaterial({ color: palette[index % palette.length], side: THREE.DoubleSide, roughness: .8 }))
  const baseMaterial = new THREE.MeshBasicMaterial({ color: '#79838d', wireframe: true, transparent: true, opacity: .28, depthWrite: false })
  const geometries: THREE.BufferGeometry[] = []
  const controlMaterial = new THREE.LineBasicMaterial({ color: '#e87916', depthTest: false })
  const renderWarnings: string[] = []
  try {
    let vertices = 0
    const partBoxes: { name: string; type?: string; box: THREE.Box3; surfaceBoxes: THREE.Box3[] }[] = buffers.map((_, idx) => ({
      name: (partNames[idx] || '').trim() || `Part ${idx + 1}`,
      type: partTypes[idx] || undefined,
      box: new THREE.Box3(),
      surfaceBoxes: [],
    }))
    for (const [part, buffer] of [...buffers,...baseBuffers].entries()) for (const surface of decodeMesh(buffer)) {
      if (!surface.positions.length) continue
      vertices += surface.positions.length / 3
      if (vertices > 500_000 || !surface.positions.every(Number.isFinite) || !surface.normals.every(Number.isFinite) || surface.indices.some(index => index >= surface.positions.length / 3)) throw new Error('Invalid or oversized native view mesh')
      const geometry = new THREE.BufferGeometry()
      geometries.push(geometry)
      geometry.setAttribute('position', new THREE.BufferAttribute(surface.positions, 3))
      geometry.setAttribute('normal', new THREE.BufferAttribute(surface.normals, 3))
      if (surface.indices.length) geometry.setIndex(new THREE.BufferAttribute(surface.indices, 1))
      const mesh = new THREE.Mesh(geometry, part < buffers.length ? materials[part] : baseMaterial)
      scene.add(mesh)
      if (part < buffers.length) {
        const surfBox = new THREE.Box3().setFromObject(mesh)
        if (!surfBox.isEmpty()) {
          partBoxes[part].surfaceBoxes.push(surfBox)
          partBoxes[part].box.union(surfBox)
        }
      }
    }
    const bounds = new THREE.Box3()
    for (const item of scene.children) if (item instanceof THREE.Mesh) bounds.expandByObject(item)
    const geometry_audit = computeGeometryAudit(partBoxes, bounds)
    let framingBounds = bounds
    if (Array.isArray(annotations.focus_geoms) && annotations.focus_geoms.length > 0) {
      const wanted = new Set(annotations.focus_geoms.map(n => n.trim().toLowerCase()).filter(Boolean))
      const focused = new THREE.Box3()
      for (const p of partBoxes) {
        if (!p.box.isEmpty() && wanted.has(p.name.toLowerCase())) focused.union(p.box)
      }
      if (!focused.isEmpty()) {
        framingBounds = focused
      } else if (wanted.size > 0) {
        renderWarnings.push(`focus_geoms matched no geometry (${annotations.focus_geoms.join(', ')}); framed full model instead.`)
      }
    }
    let controlPoints = 0
    for (const control of silhouette ? [] : controls) {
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
    const center = framingBounds.getCenter(new THREE.Vector3()), extent = framingBounds.getSize(new THREE.Vector3())
    const radius = extent.length() / 2
    const sceneRadius = bounds.getSize(new THREE.Vector3()).length() / 2
    if (!Number.isFinite(radius) || radius <= 0 || !Number.isFinite(sceneRadius) || sceneRadius <= 0) throw new Error('No finite geometry to render')
    const camRadius = Math.max(radius, sceneRadius)
    const output = document.createElement('canvas')
    output.width = output.height = silhouette ? tile : tile * 2
    const ctx = output.getContext('2d')
    if (!ctx) throw new Error('Engineering view canvas unavailable')
    renderer.setSize(tile, tile, false)
    const half = radius * 1.22
    const camera = new THREE.OrthographicCamera(-half, half, half, -half, camRadius / 100, camRadius * 20)
    const allViews = [
      { name: 'TOP · X/Y · nose −X up', dir: [0,0,1], up: [-1,0,0] },
      { name: 'SIDE · X/Z', dir: [0,-1,0], up: [0,0,1] },
      { name: 'FRONT · Y/Z', dir: [-1,0,0], up: [0,0,1] },
      { name: 'ISOMETRIC', dir: [1,-1,1], up: [0,0,1] },
    ]
    const views = silhouette ? [allViews[{ top_ortho: 0, side_ortho: 1, front_ortho: 2 }[silhouette]]] : allViews
    // 1/2/5 grid intervals, with the exact scale written into every tile.
    const raw = 2 * half / 8, magnitude = 10 ** Math.floor(Math.log10(raw))
    const spacing = [1,2,5,10].find(value => value * magnitude >= raw)! * magnitude
    const gridPixels = spacing / (2 * half) * tile
    for (const [index, view] of views.entries()) {
      const x = index % 2 * tile, y = Math.floor(index / 2) * tile
      camera.up.fromArray(view.up)
      camera.position.copy(center).add(new THREE.Vector3().fromArray(view.dir).normalize().multiplyScalar(camRadius * 5))
      camera.lookAt(center)
      camera.updateMatrixWorld()
      renderer.render(scene, camera)
      ctx.drawImage(renderer.domElement, x, y)
      if (silhouette) continue
      ctx.save()
      ctx.beginPath(); ctx.rect(x,y,tile,tile); ctx.clip()
      ctx.strokeStyle = 'rgba(90,110,130,.18)'
      ctx.lineWidth = 1
      for (let offset = tile / 2 % gridPixels; offset < tile; offset += gridPixels) {
        ctx.beginPath(); ctx.moveTo(x + offset,y); ctx.lineTo(x + offset,y + tile); ctx.stroke()
        ctx.beginPath(); ctx.moveTo(x,y + offset); ctx.lineTo(x + tile,y + offset); ctx.stroke()
      }
      ctx.font = '14px sans-serif'; ctx.fillStyle = '#162333'
      ctx.fillText(view.name, x + 16, y + 24)
      ctx.font = '12px sans-serif'
      ctx.fillText(`grid ${spacing.toPrecision(3)} ${annotations.length_unit}`, x + 16, y + tile - 16)
      let annotationRow = 0
      for (const [label, point, color] of [['CG', annotations.cg, '#ca3c28'], ['NP', annotations.neutral_point, '#7c3aed']] as const) {
        if (!point) continue
        if (point.length !== 3 || !point.every(Number.isFinite)) throw new Error('View annotation must have three finite native coordinates')
        const projected = new THREE.Vector3(...point).project(camera)
        const px = x + (projected.x + 1) * tile / 2, py = y + (1 - projected.y) * tile / 2
        ctx.fillStyle = color
        ctx.beginPath(); ctx.arc(px,py,5,0,2*Math.PI); ctx.fill()
        const lx = x + tile - 108, ly = y + 48 + annotationRow++ * 22
        ctx.strokeStyle = color
        ctx.beginPath(); ctx.moveTo(px, py); ctx.lineTo(lx - 6, ly - 4); ctx.stroke()
        ctx.fillStyle = '#f5f7fa'; ctx.fillRect(lx - 4, ly - 14, 108, 20)
        ctx.fillStyle = color; ctx.fillText(`${label} (provided)`, lx, ly)
      }
      // Project the native axes with the same camera, including end-on directions.
      const ox = x + tile - 70, oy = y + tile - 65
      for (const [label, axis, color] of [['+X', [1,0,0], '#b93a36'], ['+Y', [0,1,0], '#39713c'], ['+Z', [0,0,1], '#295ea4']] as const) {
        const direction = new THREE.Vector3(...axis).transformDirection(camera.matrixWorldInverse)
        const dx = direction.x * 32, dy = -direction.y * 32
        ctx.strokeStyle = color; ctx.fillStyle = color
        if (Math.hypot(dx, dy) < 2) {
          ctx.beginPath(); ctx.arc(ox, oy, 4, 0, Math.PI*2); ctx.stroke()
          ctx.fillText(`${label} ${direction.z < 0 ? '⊗' : '⊙'}`, ox + 8, oy + 14)
        } else {
          const angle = Math.atan2(dy, dx)
          ctx.beginPath(); ctx.moveTo(ox,oy); ctx.lineTo(ox+dx,oy+dy)
          ctx.moveTo(ox+dx-7*Math.cos(angle-.5),oy+dy-7*Math.sin(angle-.5)); ctx.lineTo(ox+dx,oy+dy)
          ctx.lineTo(ox+dx-7*Math.cos(angle+.5),oy+dy-7*Math.sin(angle+.5)); ctx.stroke()
          ctx.fillText(label, ox+dx+4, oy+dy-4)
        }
      }
      for (let part = 0; part < Math.min(buffers.length, 12); part++) {
        ctx.fillStyle = palette[part % palette.length]; ctx.fillRect(x+16, y+44+part*16, 10, 10)
        const rawLabel = (partNames[part] || '').trim() || `Part ${part+1}`
        const label = rawLabel.length > 22 ? `${rawLabel.slice(0, 21)}…` : rawLabel
        ctx.fillStyle = '#162333'; ctx.fillText(label, x+32, y+53+part*16)
      }
      if (baseBuffers.length) { ctx.fillStyle = '#536171'; ctx.fillText('Base: gray wireframe · Candidate: solid', x+16, y+tile-34) }
      if (index === 1 && provenance && (provenance.model_label || provenance.snapshot_ref || provenance.snapshot_sha256)) {
        const tagParts: string[] = []
        if (provenance.model_label) tagParts.push(provenance.model_label.slice(0, 18))
        if (provenance.snapshot_ref) tagParts.push(`ref:${provenance.snapshot_ref.slice(0, 8)}`)
        if (provenance.snapshot_sha256) tagParts.push(`sha:${provenance.snapshot_sha256.slice(0, 8)}`)
        let stamp = tagParts.join(' · ')
        ctx.font = '11px monospace'
        const maxStampWidth = Math.max(80, tile - 124)
        while (stamp.length > 8 && ctx.measureText(stamp).width > maxStampWidth) {
          stamp = `${stamp.slice(0, -2)}…`
        }
        const tw = Math.min(ctx.measureText(stamp).width, maxStampWidth)
        ctx.fillStyle = 'rgba(245,247,250,0.88)'
        ctx.fillRect(x + tile - tw - 18, y + 8, tw + 12, 18)
        ctx.fillStyle = '#334155'
        ctx.fillText(stamp, x + tile - tw - 12, y + 21, maxStampWidth)
      }
      ctx.restore()
      ctx.strokeStyle = '#cbd5e1'; ctx.strokeRect(x + .5,y + .5,tile - 1,tile - 1)
    }
    const blob = await new Promise<Blob>((resolve,reject) => output.toBlob(value => value ? resolve(value) : reject(new Error('PNG encoding failed')), 'image/png'))
    return { bytes: new Uint8Array(await blob.arrayBuffer()), width: output.width, height: output.height,
      bounds: { min: bounds.min.toArray(), max: bounds.max.toArray() }, grid_spacing: spacing, length_unit: annotations.length_unit,
      geometry_audit,
      render_warnings: renderWarnings,
      ...(silhouette ? { view_type: silhouette } : {}) }
  } finally {
    for (const geometry of geometries) geometry.dispose()
    for (const material of materials) material.dispose()
    controlMaterial.dispose()
    baseMaterial.dispose()
    releaseEngineeringRenderer()
  }
}
