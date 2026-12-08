/** 3D Cp/Vorticity/Shaded mesh + wakes + wireframe + symmetry + CG/Axes inside the unified scene. */
import { useThree } from '@react-three/fiber'
import { useCallback, useEffect, useSyncExternalStore } from 'react'
import * as THREE from 'three'
import { useViewer } from '../../viewer/store'
import { useClippingPlanes } from '../../viewport/clipping'
import { cpCacheKey, getCpGeometrySnapshot, subscribeCpGeometry } from './cpFieldGeometry'

const getNullSnapshot = () => null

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

  const key = open && adb
    ? cpCacheKey(caseIndex, quantity, smooth, wireframe, wakes, wakeSurfaces, manualRange)
    : ''

  const subscribe = useCallback(
    (onStoreChange: () => void) => {
      if (!open || !adb || !key) return () => {}
      return subscribeCpGeometry(
        adb,
        key,
        caseIndex,
        quantity,
        smooth,
        wireframe,
        wakes,
        wakeSurfaces,
        manualRange,
        onStoreChange,
      )
    },
    [open, adb, key, caseIndex, quantity, smooth, wireframe, wakes, wakeSurfaces, manualRange],
  )

  const getSnapshot = useCallback(
    () => (open && adb && key ? getCpGeometrySnapshot(adb, key) : null),
    [open, adb, key],
  )

  const built = useSyncExternalStore(subscribe, getSnapshot, getNullSnapshot)

  useEffect(() => {
    invalidate()
  }, [built, mirror, showCG, showAxes, clippingPlanes, invalidate])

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
