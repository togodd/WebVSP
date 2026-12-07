import { useThree } from '@react-three/fiber'
import { useEffect, useMemo } from 'react'
import * as THREE from 'three'
import { decodeMesh } from '../api/mesh'
import { useCandidateView } from '../agent/candidateView'
import { useClippingPlanes } from './clipping'

/**
 * The Agent's current candidate, drawn on top of the live model.
 *
 * It is a viewing aid only: geometry comes from the isolated worker's native mesh, and
 * nothing here writes to the engine. A distinct colour and slight transparency keep it
 * distinguishable from the user's own model.
 */
export function CandidateView() {
  const meshes = useCandidateView((state) => state.meshes)
  const baseMeshes = useCandidateView((state) => state.baseMeshes)
  const geometryMeshes = useCandidateView((state) => state.geometryMeshes)
  const highlightGeomId = useCandidateView((state) => state.highlightGeomId)
  const revision = useCandidateView((state) => state.revision)
  const mode = useCandidateView((state) => state.mode)
  const compareOverlays = useCandidateView((state) => state.compareOverlays)
  const clippingPlanes = useClippingPlanes()
  const invalidate = useThree((s) => s.invalidate)
  useEffect(() => {
    invalidate()
  }, [clippingPlanes, compareOverlays, invalidate])

  const compareBuilt = useMemo(() => {
    return compareOverlays
      .filter((item) => item.visible && item.meshes.length > 0)
      .map((item) => {
        const geometries: THREE.BufferGeometry[] = []
        for (const buffer of item.meshes) {
          for (const surface of decodeMesh(buffer)) {
            if (!surface.positions.length) continue
            if (surface.nw !== 0 && !surface.indices.length) continue
            if (!surface.positions.every(Number.isFinite)) continue
            const geometry = new THREE.BufferGeometry()
            geometry.setAttribute('position', new THREE.BufferAttribute(surface.positions, 3))
            if (surface.normals.length === surface.positions.length) {
              geometry.setAttribute('normal', new THREE.BufferAttribute(surface.normals, 3))
            }
            if (surface.indices.length) geometry.setIndex(new THREE.BufferAttribute(surface.indices, 1))
            else geometry.computeVertexNormals()
            geometries.push(geometry)
          }
        }
        return { item, geometries }
      })
  }, [compareOverlays])
  useEffect(
    () => () => {
      for (const entry of compareBuilt) {
        for (const g of entry.geometries) g.dispose()
      }
    },
    [compareBuilt],
  )
  const preview = useMemo(() => {
    const geometries: THREE.BufferGeometry[] = []
    const geomByMesh = new Map(geometryMeshes.map((item) => [item.mesh_index, item.geom_id]))
    const add = (buffer: ArrayBuffer, isBase: boolean, geomId?: string) => {
      for (const surface of decodeMesh(buffer)) {
        if (!surface.positions.length) continue
        if (surface.nw !== 0 && !surface.indices.length) continue
        if (!surface.positions.every(Number.isFinite)) continue
        const geometry = new THREE.BufferGeometry()
        geometry.setAttribute('position', new THREE.BufferAttribute(surface.positions, 3))
        if (surface.normals.length === surface.positions.length) {
          geometry.setAttribute('normal', new THREE.BufferAttribute(surface.normals, 3))
        }
        if (surface.indices.length) geometry.setIndex(new THREE.BufferAttribute(surface.indices, 1))
        else geometry.computeVertexNormals()
        geometry.userData.isBase = isBase
        geometry.userData.geomId = geomId
        geometries.push(geometry)
      }
    }
    meshes.forEach((buffer, index) => add(buffer, false, geomByMesh.get(index)))
    for (const buffer of baseMeshes) add(buffer, true)
    return geometries
    // revision changes whenever a new candidate is shown, even for equal bytes.
  }, [meshes, baseMeshes, geometryMeshes, revision])
  useEffect(() => () => { for (const geometry of preview) geometry.dispose() }, [preview])

  const showPrimary = preview.length > 0 && mode !== 'current'
  if (!showPrimary && !compareBuilt.length) return null
  return (
    <group renderOrder={2}>
      {showPrimary &&
        preview
          .filter((geometry) => mode === 'overlay' || !geometry.userData.isBase)
          .map((geometry, index) => (
            <mesh key={`p-${index}`} geometry={geometry} renderOrder={2}>
              {geometry.userData.isBase ? (
                <meshBasicMaterial
                  color="#a6afb8"
                  wireframe
                  transparent
                  opacity={0.3}
                  depthWrite={false}
                  clippingPlanes={clippingPlanes}
                />
              ) : (
                <meshStandardMaterial
                  color={geometry.userData.geomId === highlightGeomId ? '#f0b45a' : '#7aa4d9'}
                  side={THREE.DoubleSide}
                  roughness={0.55}
                  metalness={0.05}
                  clippingPlanes={clippingPlanes}
                  transparent={mode === 'overlay'}
                  opacity={mode === 'overlay' ? 0.6 : 1}
                  depthWrite={mode !== 'overlay'}
                />
              )}
            </mesh>
          ))}
      {compareBuilt.map(({ item, geometries }) => (
        <group key={item.id}>
          {geometries.map((geometry, idx) => (
            <mesh key={`${item.id}-${idx}`} geometry={geometry} renderOrder={2}>
              {item.wireframe ? (
                <meshBasicMaterial
                  color={item.color}
                  wireframe
                  transparent
                  opacity={item.opacity}
                  depthWrite={false}
                  clippingPlanes={clippingPlanes}
                />
              ) : (
                <meshStandardMaterial
                  color={item.color}
                  side={THREE.DoubleSide}
                  roughness={0.5}
                  metalness={0.05}
                  transparent
                  opacity={item.opacity}
                  depthWrite={false}
                  clippingPlanes={clippingPlanes}
                />
              )}
            </mesh>
          ))}
        </group>
      ))}
    </group>
  )
}
