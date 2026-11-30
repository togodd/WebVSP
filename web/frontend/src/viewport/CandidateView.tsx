import { useEffect, useMemo } from 'react'
import * as THREE from 'three'
import { decodeMesh } from '../api/mesh'
import { useCandidateView } from '../agent/candidateView'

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
  const revision = useCandidateView((state) => state.revision)
  const preview = useMemo(() => {
    const geometries: THREE.BufferGeometry[] = []
    for (const buffer of [...meshes,...baseMeshes]) {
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
        geometry.userData.isBase = baseMeshes.includes(buffer)
        geometries.push(geometry)
      }
    }
    return geometries
    // revision changes whenever a new candidate is shown, even for equal bytes.
  }, [meshes, baseMeshes, revision])
  useEffect(() => () => { for (const geometry of preview) geometry.dispose() }, [preview])

  if (!preview.length) return null
  return (
    <group renderOrder={2}>
      {preview.map((geometry, index) => (
        <mesh key={index} geometry={geometry} renderOrder={2}>
          {geometry.userData.isBase ? <meshBasicMaterial color="#a6afb8" wireframe transparent opacity={.3} depthWrite={false} />
            : <meshStandardMaterial color="#7aa4d9" side={THREE.DoubleSide} roughness={0.55} metalness={0.05} />}
        </mesh>
      ))}
    </group>
  )
}
