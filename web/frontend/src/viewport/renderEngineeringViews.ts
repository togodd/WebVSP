/** Deterministic orthographic engineering views of native VSPM tessellation. */
import * as THREE from 'three'
import { decodeMesh } from '../api/mesh'
import { isSoftwareWebGL } from './renderPolicy'

export interface ViewAnnotations {
  length_unit: 'm' | 'ft' | 'native'
  silhouette_view?: 'top_ortho' | 'side_ortho' | 'front_ortho'
  cg?: [number, number, number]
  neutral_point?: [number, number, number]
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
  controls: { segments: [number,number,number][] }[] = [], baseBuffers: ArrayBuffer[] = []) {
  if (!Number.isInteger(tile) || tile < 256 || tile > 1024) throw new Error('View tile must be 256–1024 pixels')
  const renderer = engineeringRenderer()
  const scene = new THREE.Scene()
  const silhouette = annotations.silhouette_view
  scene.background = new THREE.Color(silhouette ? '#ffffff' : '#f5f7fa')
  scene.add(new THREE.HemisphereLight(0xffffff, 0x64748b, 2.8))
  const light = new THREE.DirectionalLight(0xffffff, 2)
  light.position.set(2, -3, 5)
  scene.add(light)
  const palette = ['#527f9c', '#ad684d', '#62865a', '#8669a6', '#aa872f', '#487f80']
  const materials = buffers.map((_, index) => silhouette
    ? new THREE.MeshBasicMaterial({ color: '#000000', side: THREE.DoubleSide })
    : sharedSoftware
    ? new THREE.MeshLambertMaterial({ color: palette[index % palette.length], side: THREE.DoubleSide })
    : new THREE.MeshStandardMaterial({ color: palette[index % palette.length], side: THREE.DoubleSide, roughness: .8 }))
  const baseMaterial = new THREE.MeshBasicMaterial({ color: '#79838d', wireframe: true, transparent: true, opacity: .28, depthWrite: false })
  const geometries: THREE.BufferGeometry[] = []
  const controlMaterial = new THREE.LineBasicMaterial({ color: '#e87916', depthTest: false })
  try {
    let vertices = 0
    for (const [part, buffer] of [...buffers,...baseBuffers].entries()) for (const surface of decodeMesh(buffer)) {
      if (!surface.positions.length) continue
      vertices += surface.positions.length / 3
      if (vertices > 500_000 || !surface.positions.every(Number.isFinite) || !surface.normals.every(Number.isFinite) || surface.indices.some(index => index >= surface.positions.length / 3)) throw new Error('Invalid or oversized native view mesh')
      const geometry = new THREE.BufferGeometry()
      geometries.push(geometry)
      geometry.setAttribute('position', new THREE.BufferAttribute(surface.positions, 3))
      geometry.setAttribute('normal', new THREE.BufferAttribute(surface.normals, 3))
      if (surface.indices.length) geometry.setIndex(new THREE.BufferAttribute(surface.indices, 1))
      scene.add(new THREE.Mesh(geometry, part < buffers.length ? materials[part] : baseMaterial))
    }
    const bounds = new THREE.Box3()
    for (const item of scene.children) if (item instanceof THREE.Mesh) bounds.expandByObject(item)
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
    const center = bounds.getCenter(new THREE.Vector3()), extent = bounds.getSize(new THREE.Vector3())
    const radius = extent.length() / 2
    if (!Number.isFinite(radius) || radius <= 0) throw new Error('No finite geometry to render')
    const output = document.createElement('canvas')
    output.width = output.height = silhouette ? tile : tile * 2
    const ctx = output.getContext('2d')
    if (!ctx) throw new Error('Engineering view canvas unavailable')
    renderer.setSize(tile, tile, false)
    const half = radius * 1.22
    const camera = new THREE.OrthographicCamera(-half, half, half, -half, radius / 100, radius * 20)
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
      camera.position.copy(center).add(new THREE.Vector3().fromArray(view.dir).normalize().multiplyScalar(radius * 5))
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
      for (let part = 0; part < Math.min(buffers.length, 8); part++) {
        ctx.fillStyle = palette[part % palette.length]; ctx.fillRect(x+16, y+44+part*17, 10, 10)
        ctx.fillStyle = '#162333'; ctx.fillText(`Part ${part+1}`, x+32, y+53+part*17)
      }
      if (baseBuffers.length) { ctx.fillStyle = '#536171'; ctx.fillText('Base: gray wireframe · Candidate: solid', x+16, y+tile-34) }
      ctx.restore()
      ctx.strokeStyle = '#cbd5e1'; ctx.strokeRect(x + .5,y + .5,tile - 1,tile - 1)
    }
    const blob = await new Promise<Blob>((resolve,reject) => output.toBlob(value => value ? resolve(value) : reject(new Error('PNG encoding failed')), 'image/png'))
    return { bytes: new Uint8Array(await blob.arrayBuffer()), width: output.width, height: output.height,
      bounds: { min: bounds.min.toArray(), max: bounds.max.toArray() }, grid_spacing: spacing, length_unit: annotations.length_unit,
      ...(silhouette ? { view_type: silhouette } : {}) }
  } finally {
    for (const geometry of geometries) geometry.dispose()
    for (const material of materials) material.dispose()
    controlMaterial.dispose()
    baseMaterial.dispose()
    releaseEngineeringRenderer()
  }
}
