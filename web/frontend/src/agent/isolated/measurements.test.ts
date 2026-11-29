import { describe, expect, it } from 'vitest'
import type { ModelQueries } from './model'
import { createMeasurements } from './measurements'

function blankMeasurements() {
  // BLANK is a real geometry with a VSPM header and zero tessellated surfaces.
  const mesh = new Uint8Array(8)
  new DataView(mesh.buffer).setUint32(0, 0x4d505356, true)
  const model = {
    geometryTree: async () => ({ geoms: [{ id: 'blank', type: 'BLANK', name: 'Marker' }] }),
    call: async (op: string, id: string) => {
      expect([op, id]).toEqual(['mesh', 'blank'])
      return mesh
    },
  } as unknown as ModelQueries
  return createMeasurements(model)
}

describe('candidate tessellation', () => {
  it('allows a valid surface-free candidate when rendering is optional', async () => {
    await expect(blankMeasurements().collectMeshes(true)).resolves.toEqual([])
  })
  it('explains why an explicit surface preview is unavailable', async () => {
    await expect(blankMeasurements().collectMeshes()).rejects.toThrow('no previewable native surfaces')
  })
})
