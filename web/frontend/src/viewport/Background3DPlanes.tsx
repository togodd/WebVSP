import { useFrame, useThree } from '@react-three/fiber'
import { useEffect, useMemo, useRef, useState } from 'react'
import * as THREE from 'three'
import { readEngineFile } from '../api/wasmEngine'
import { useMirror } from '../mirror/store'
import type { MBg3dPlane } from '../mirror/types'

function guessImageMime(path: string): string {
  const lower = path.toLowerCase()
  if (lower.endsWith('.png')) return 'image/png'
  if (lower.endsWith('.jpg') || lower.endsWith('.jpeg')) return 'image/jpeg'
  if (lower.endsWith('.webp')) return 'image/webp'
  if (lower.endsWith('.gif')) return 'image/gif'
  if (lower.endsWith('.bmp')) return 'image/bmp'
  return 'application/octet-stream'
}

async function decodeCanvasTexture(
  bytes: Uint8Array<ArrayBuffer>,
  path: string,
  rot: number,
  flipLR: boolean,
  flipUD: boolean,
  autoTrans: boolean,
): Promise<THREE.CanvasTexture> {
  const blob = new Blob([bytes], { type: guessImageMime(path) })
  const url = URL.createObjectURL(blob)
  try {
    const img = await new Promise<HTMLImageElement>((resolve, reject) => {
      const el = new Image()
      el.onload = () => resolve(el)
      el.onerror = () => reject(new Error(`Failed to decode Background3D image: ${path}`))
      el.src = url
    })
    const srcW = Math.max(1, img.naturalWidth || img.width)
    const srcH = Math.max(1, img.naturalHeight || img.height)
    const rotSteps = ((rot % 4) + 4) % 4
    const swapped = rotSteps === 1 || rotSteps === 3
    const outW = swapped ? srcH : srcW
    const outH = swapped ? srcW : srcH

    const canvas = document.createElement('canvas')
    canvas.width = outW
    canvas.height = outH
    const ctx = canvas.getContext('2d', { willReadFrequently: autoTrans })
    if (!ctx) throw new Error('2D canvas unavailable for Background3D texture')

    ctx.save()
    ctx.translate(outW / 2, outH / 2)
    ctx.scale(flipLR ? -1 : 1, flipUD ? -1 : 1)
    if (rotSteps !== 0) ctx.rotate((rotSteps * Math.PI) / 2)
    ctx.drawImage(img, -srcW / 2, -srcH / 2, srcW, srcH)
    ctx.restore()

    if (autoTrans) {
      const imgData = ctx.getImageData(0, 0, outW, outH)
      const d = imgData.data
      for (let i = 0; i < d.length; i += 4) {
        // Match OpenVSP Image.cpp:371 — convert opaque pixels only so semi-transparent PNG fringes stay smooth.
        if (d[i + 3] === 255) {
          d[i + 3] = Math.max(0, Math.min(255, Math.floor((765 - (d[i] + d[i + 1] + d[i + 2])) / 3)))
          d[i] = 0
          d[i + 1] = 0
          d[i + 2] = 0
        }
      }
      ctx.putImageData(imgData, 0, 0)
    }

    const tex = new THREE.CanvasTexture(canvas)
    tex.colorSpace = THREE.SRGBColorSpace
    tex.needsUpdate = true
    return tex
  } finally {
    URL.revokeObjectURL(url)
  }
}

function Background3DPlaneMesh({ bg }: { bg: MBg3dPlane }) {
  const { invalidate } = useThree()
  const meshRef = useRef<THREE.Mesh>(null)
  const texRef = useRef<THREE.CanvasTexture | null>(null)
  const [texture, setTexture] = useState<THREE.CanvasTexture | null>(null)
  const viewDirTmp = useMemo(() => new THREE.Vector3(), [])

  const [nx, ny, nz] = bg.normal
  const normalVec = useMemo(() => {
    const v = new THREE.Vector3(nx, ny, nz)
    if (v.lengthSq() > 1e-9) v.normalize()
    else v.set(-1, 0, 0)
    return v
  }, [nx, ny, nz])

  const [[c0x, c0y, c0z], [c1x, c1y, c1z], [c2x, c2y, c2z], [c3x, c3y, c3z]] = bg.corners
  const geometry = useMemo(() => {
    const geo = new THREE.BufferGeometry()
    geo.setAttribute(
      'position',
      new THREE.Float32BufferAttribute([c0x, c0y, c0z, c1x, c1y, c1z, c2x, c2y, c2z, c3x, c3y, c3z], 3),
    )
    geo.setAttribute('uv', new THREE.Float32BufferAttribute([0, 0, 1, 0, 1, 1, 0, 1], 2))
    geo.setIndex([0, 1, 2, 0, 2, 3])
    geo.computeVertexNormals()
    return geo
  }, [c0x, c0y, c0z, c1x, c1y, c1z, c2x, c2y, c2z, c3x, c3y, c3z])

  useEffect(() => () => geometry.dispose(), [geometry])

  // Dispose active GPU texture only on unmount (never while still bound in React state).
  useEffect(() => () => {
    texRef.current?.dispose()
    texRef.current = null
  }, [])

  // Re-trigger frameloop="demand" whenever alignment visibility criteria change.
  useEffect(() => {
    invalidate()
  }, [bg.visAlign, bg.visTol, nx, ny, nz, bg.rear, invalidate])

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const bytes = await readEngineFile(bg.file)
        if (cancelled) return
        const tex = await decodeCanvasTexture(bytes, bg.file, bg.rot, bg.flipLR, bg.flipUD, bg.autoTrans)
        if (cancelled) {
          tex.dispose()
          return
        }
        setTexture((prev) => {
          if (prev && prev !== tex) prev.dispose()
          texRef.current = tex
          return tex
        })
        invalidate()
      } catch {
        if (!cancelled) {
          setTexture((prev) => {
            prev?.dispose()
            texRef.current = null
            return null
          })
        }
      }
    })()
    return () => {
      cancelled = true
    }
  }, [bg.file, bg.texId, bg.rot, bg.flipLR, bg.flipUD, bg.autoTrans, invalidate])

  useFrame(({ camera }) => {
    const mesh = meshRef.current
    if (!mesh) return
    if (!bg.visAlign) {
      mesh.visible = true
      return
    }
    camera.getWorldDirection(viewDirTmp)
    const dotAbs = THREE.MathUtils.clamp(Math.abs(viewDirTmp.dot(normalVec)), 0, 1)
    const angleDeg = THREE.MathUtils.radToDeg(Math.acos(dotAbs))
    mesh.visible = angleDeg <= bg.visTol
  })

  if (!texture) return null

  return (
    <mesh ref={meshRef} geometry={geometry} name={bg.id} renderOrder={-2}>
      <meshBasicMaterial
        map={texture}
        side={bg.rear ? THREE.DoubleSide : THREE.FrontSide}
        transparent
        depthWrite={!bg.autoTrans}
        toneMapped={false}
      />
    </mesh>
  )
}

/** Renders active OpenVSP Background3D reference image planes mirrored from WebMirror ViewState. */
export function Background3DPlanes() {
  const planes = useMirror((s) => s.viewState?.bg3d)
  if (!planes?.length) return null
  return (
    <group name="vsp-background3d-planes">
      {planes.map((bg) => (
        <Background3DPlaneMesh key={bg.id} bg={bg} />
      ))}
    </group>
  )
}
