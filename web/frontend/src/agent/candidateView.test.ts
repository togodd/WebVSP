import { beforeEach, describe, expect, it } from 'vitest'
import { useCandidateView } from './candidateView'

function triangleMesh(): ArrayBuffer {
  const buffer = new ArrayBuffer(104)
  const view = new DataView(buffer)
  for (const [offset, value] of [[0, 'V'], [1, 'S'], [2, 'P'], [3, 'M']] as const) {
    view.setUint8(offset, value.charCodeAt(0))
  }
  view.setUint32(4, 1, true)
  view.setUint32(8, 3, true)
  view.setUint32(12, 0, true)
  view.setUint32(16, 3, true)
  const positions = [0, 0, 0, 1, 0, 0, 0, 1, 0]
  positions.forEach((value, index) => view.setFloat32(20 + index * 4, value, true))
  const indices = [0, 1, 2]
  indices.forEach((value, index) => view.setUint32(92 + index * 4, value, true))
  return buffer
}

describe('candidate view geometry mapping', () => {
  beforeEach(() => useCandidateView.getState().clear())

  it('focuses and highlights the requested candidate mesh', () => {
    const mesh = triangleMesh()
    useCandidateView.getState().show({
      label: 'candidate',
      digest: 'digest',
      meshes: [mesh],
      geometryMeshes: [{ geom_id: 'wing', name: 'Wing', type: 'Wing', mesh_index: 0 }],
      snapshot: { snapshot_sha256: 'digest' },
    })
    expect(useCandidateView.getState().focusGeom('missing')).toBe(false)
    expect(useCandidateView.getState().focusGeom('wing')).toBe(true)
    const state = useCandidateView.getState()
    expect(state.highlightGeomId).toBe('wing')
    expect(state.mode).toBe('candidate')
    expect(state.focusBounds).toMatchObject({ min: [0, 0, 0], max: [1, 1, 0] })
  })

  it('clears stale highlight and mapping when a new candidate is shown', () => {
    const mesh = triangleMesh()
    useCandidateView.getState().show({ label: 'one', digest: 'a', meshes: [mesh], geometryMeshes: [{ geom_id: 'wing', name: 'Wing', type: 'Wing', mesh_index: 0 }], snapshot: { snapshot_sha256: 'a' } })
    useCandidateView.getState().focusGeom('wing')
    useCandidateView.getState().show({ label: 'two', digest: 'b', meshes: [mesh], snapshot: { snapshot_sha256: 'b' } })
    expect(useCandidateView.getState().highlightGeomId).toBeNull()
    expect(useCandidateView.getState().focusBounds).toBeNull()
    expect(useCandidateView.getState().geometryMeshes).toEqual([])
  })
})
