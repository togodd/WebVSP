/** Deterministic orthographic engineering views of native VSPM tessellation. */
import * as THREE from 'three'
import { decodeMesh } from '../api/mesh'

export interface ViewAnnotations {
  length_unit: 'm' | 'ft' | 'native'
  cg?: [number, number, number]
  neutral_point?: [number, number, number]
}

export async function renderEngineeringViews(buffers: ArrayBuffer[], annotations: ViewAnnotations, tile = 512,
  controls: { segments: [number,number,number][] }[] = []) {
  if (!Number.isInteger(tile) || tile < 256 || tile > 1024) throw new Error('View tile must be 256–1024 pixels')
  const scene = new THREE.Scene()
  scene.background = new THREE.Color('#f5f7fa')
  scene.add(new THREE.HemisphereLight(0xffffff, 0x64748b, 2.8))
  const light = new THREE.DirectionalLight(0xffffff, 2)
  light.position.set(2, -3, 5)
  scene.add(light)
  const material = new THREE.MeshStandardMaterial({ color: 0x527f9c, side: THREE.DoubleSide, roughness: .8 })
  const geometries: THREE.BufferGeometry[] = []
  const controlMaterial = new THREE.LineBasicMaterial({ color: '#e87916', depthTest: false })
  let renderer: THREE.WebGLRenderer | undefined
  try {
    let vertices = 0
    for (const buffer of buffers) for (const surface of decodeMesh(buffer)) {
      if (!surface.positions.length) continue
      vertices += surface.positions.length / 3
      if (vertices > 500_000 || !surface.positions.every(Number.isFinite) || !surface.normals.every(Number.isFinite) || surface.indices.some(index => index >= surface.positions.length / 3)) throw new Error('Invalid or oversized native view mesh')
      const geometry = new THREE.BufferGeometry()
      geometries.push(geometry)
      geometry.setAttribute('position', new THREE.BufferAttribute(surface.positions, 3))
      geometry.setAttribute('normal', new THREE.BufferAttribute(surface.normals, 3))
      if (surface.indices.length) geometry.setIndex(new THREE.BufferAttribute(surface.indices, 1))
      scene.add(new THREE.Mesh(geometry, material))
    }
    const bounds = new THREE.Box3()
    for (const item of scene.children) if (item instanceof THREE.Mesh) bounds.expandByObject(item)
    let controlPoints = 0
    for (const control of controls) {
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
    output.width = output.height = tile * 2
    const ctx = output.getContext('2d')
    if (!ctx) throw new Error('Engineering view canvas unavailable')
    renderer = new THREE.WebGLRenderer({ antialias: true, preserveDrawingBuffer: true })
    renderer.setPixelRatio(1)
    renderer.setSize(tile, tile, false)
    const half = radius * 1.22
    const camera = new THREE.OrthographicCamera(-half, half, half, -half, radius / 100, radius * 20)
    const views = [
      { name: 'TOP · X/Y', dir: [0,0,1], up: [1,0,0] },
      { name: 'SIDE · X/Z', dir: [0,-1,0], up: [0,0,1] },
      { name: 'FRONT · Y/Z', dir: [-1,0,0], up: [0,0,1] },
      { name: 'ISOMETRIC', dir: [1,-1,1], up: [0,0,1] },
    ]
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
      for (const [label, point, color] of [['CG', annotations.cg, '#ca3c28'], ['NP', annotations.neutral_point, '#7c3aed']] as const) {
        if (!point) continue
        if (point.length !== 3 || !point.every(Number.isFinite)) throw new Error('View annotation must have three finite native coordinates')
        const projected = new THREE.Vector3(...point).project(camera)
        const px = x + (projected.x + 1) * tile / 2, py = y + (1 - projected.y) * tile / 2
        ctx.fillStyle = color
        ctx.beginPath(); ctx.arc(px,py,5,0,2*Math.PI); ctx.fill()
        ctx.fillText(`${label} (provided)`,px + 8,py - 8)
      }
      ctx.restore()
      ctx.strokeStyle = '#cbd5e1'; ctx.strokeRect(x + .5,y + .5,tile - 1,tile - 1)
    }
    const blob = await new Promise<Blob>((resolve,reject) => output.toBlob(value => value ? resolve(value) : reject(new Error('PNG encoding failed')), 'image/png'))
    return { bytes: new Uint8Array(await blob.arrayBuffer()), width: output.width, height: output.height,
      bounds: { min: bounds.min.toArray(), max: bounds.max.toArray() }, grid_spacing: spacing, length_unit: annotations.length_unit }
  } finally {
    for (const geometry of geometries) geometry.dispose()
    material.dispose()
    controlMaterial.dispose()
    renderer?.dispose()
    renderer?.forceContextLoss()
  }
}
