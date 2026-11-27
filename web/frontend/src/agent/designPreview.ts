import * as THREE from 'three'
import { OrbitControls } from 'three/addons/controls/OrbitControls.js'
import { decodeMesh } from '../api/mesh'
import './designPreview.css'

let closeCurrent: (() => void) | undefined

/** Show native surfaces in a separate, read-only view with no live model API. */
export function showCandidatePreview(buffers: ArrayBuffer[], name: string, digest: string) {
  closeCurrent?.()
  const dialog = document.createElement('dialog')
  dialog.className = 'agent-design-preview'
  dialog.setAttribute('aria-labelledby', 'agent-design-preview-title')
  const title = document.createElement('h2')
  title.id = 'agent-design-preview-title'
  const zh = document.documentElement.lang.toLowerCase().startsWith('zh')
  title.textContent = (zh ? '候选模型预览' : 'Candidate preview') + (name ? ` · ${name}` : '')
  const status = document.createElement('p')
  status.textContent = (zh ? '只读 · 当前模型未修改' : 'Read-only · Live model unchanged') + ` · ${digest.slice(0, 12)}`
  const close = document.createElement('button')
  close.type = 'button'
  close.textContent = zh ? '关闭' : 'Close'
  close.autofocus = true
  const header = document.createElement('header')
  const label = document.createElement('div')
  label.append(title, status)
  header.append(label, close)
  const viewport = document.createElement('div')
  viewport.className = 'agent-design-preview-viewport'
  dialog.append(header, viewport)

  const model = new THREE.Group()
  const material = new THREE.MeshStandardMaterial({ color: 0x66aadb, side: THREE.DoubleSide, roughness: .68 })
  const geometries: THREE.BufferGeometry[] = []
  const view = new THREE.Scene()
  view.background = new THREE.Color(0x17212c)
  view.add(model, new THREE.HemisphereLight(0xffffff, 0x33495b, 2))
  const key = new THREE.DirectionalLight(0xffffff, 2)
  key.position.set(4, -6, 8)
  view.add(key)
  let renderer: THREE.WebGLRenderer | undefined
  let controls: OrbitControls | undefined
  let resize: ResizeObserver | undefined
  let disposed = false
  const dispose = () => {
    if (disposed) return
    disposed = true
    if (closeCurrent === dispose) closeCurrent = undefined
    resize?.disconnect()
    controls?.dispose()
    for (const geometry of geometries) geometry.dispose()
    material.dispose()
    renderer?.dispose()
    renderer?.forceContextLoss()
    if (dialog.open) dialog.close()
    dialog.remove()
  }
  try {
    let count = 0, vertices = 0
    for (const buffer of buffers) for (const surface of decodeMesh(buffer)) {
      if (!surface.positions.length || (surface.nw !== 0 && !surface.indices.length)) continue
      vertices += surface.positions.length / 3
      if (vertices > 500_000) throw new Error('Candidate preview exceeds the 500,000 vertex limit')
      if (!surface.positions.every(Number.isFinite) || !surface.normals.every(Number.isFinite) ||
          surface.indices.some(index => index >= surface.positions.length / 3)) throw new Error('Invalid native preview mesh')
      const geometry = new THREE.BufferGeometry()
      geometries.push(geometry)
      geometry.setAttribute('position', new THREE.BufferAttribute(surface.positions, 3))
      geometry.setAttribute('normal', new THREE.BufferAttribute(surface.normals, 3))
      if (surface.indices.length) geometry.setIndex(new THREE.BufferAttribute(surface.indices, 1))
      model.add(new THREE.Mesh(geometry, material))
      count++
    }
    if (!count) throw new Error('The candidate contains no renderable native triangles')
    const bounds = new THREE.Box3().setFromObject(model)
    const sphere = bounds.getBoundingSphere(new THREE.Sphere())
    if (!Number.isFinite(sphere.radius) || sphere.radius <= 0) throw new Error('Candidate preview has no finite geometric extent')
    // Frame around the origin, independent of the candidate's native length units.
    model.position.copy(sphere.center).multiplyScalar(-1)
    const radius = sphere.radius
    const camera = new THREE.PerspectiveCamera(38, 1, radius / 1000, radius * 200)
    camera.up.set(0, 0, 1)
    camera.position.set(2.8 * radius, -2.8 * radius, 2.2 * radius)
    renderer = new THREE.WebGLRenderer({ antialias: true })
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
    renderer.domElement.setAttribute('aria-label', zh ? '候选模型三维视图' : 'Candidate 3D model')
    viewport.append(renderer.domElement)
    document.body.append(dialog)
    dialog.addEventListener('close', dispose, { once: true })
    close.addEventListener('click', dispose, { once: true })
    // Non-modal: the candidate also lives in the main viewport, and the user must stay
    // able to click the viewport's own "open in WebVSP" action while this is up.
    dialog.show()
    controls = new OrbitControls(camera, renderer.domElement)
    controls.minDistance = radius * .15
    controls.maxDistance = radius * 25
    const draw = () => renderer?.render(view, camera)
    controls.addEventListener('change', draw)
    controls.update()
    const layout = () => {
      const rect = viewport.getBoundingClientRect()
      if (!rect.width || !rect.height) return
      camera.aspect = rect.width / rect.height
      camera.updateProjectionMatrix()
      renderer?.setSize(rect.width, rect.height, false)
      draw()
    }
    resize = new ResizeObserver(layout)
    resize.observe(viewport)
    layout()
    closeCurrent = dispose
    return { surface_count: count, vertex_count: vertices }
  } catch (error) {
    dispose()
    throw error
  }
}
