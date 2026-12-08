/**
 * VSPM binary mesh codec boundary guard (`MeshBytes` in web/wasm/engine/mesh_vspm.cpp <-> `api/mesh.ts`).
 * Verifies grid surfaces (nu x nw), triangle-list meshes (nw=0), feature lines,
 * Mesh/NGon tag colors & edges, disk flags, symmetric-copy transforms, and bad-magic rejection.
 */
import { describe, expect, it } from 'vitest'
import { decodeMesh, gridLineIndices } from './mesh'

function buildVspmFixture(): ArrayBuffer {
  // Surface 0: 2x2 grid (4 verts, 6 indices); Surface 1: triangle list (nw=0, 3 verts, 3 indices)
  const s0Pos = [0, 0, 0, 1, 0, 0, 0, 1, 0, 1, 1, 0]
  const s0Norm = [0, 0, 1, 0, 0, 1, 0, 0, 1, 0, 0, 1]
  const s0Idx = [0, 1, 2, 1, 3, 2]

  const s1Pos = [2, 0, 0, 3, 0, 0, 2, 1, 0]
  const s1Norm = [0, 0, 1, 0, 0, 1, 0, 0, 1]
  const s1Idx = [0, 1, 2]

  const features = [0, 0, 0, 1, 1, 0] // 2 points = 1 segment
  const s1Edges = [2, 0, 0, 3, 0, 0] // 2 points = 1 NGon edge segment
  const identityMat = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]
  const mirrorYMat = [1, 0, 0, 0, 0, -1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1]

  const words: number[] = []
  const floats: Array<{ idx: number; val: number }> = []
  const pushU32 = (v: number) => words.push(v >>> 0)
  const pushI32 = (v: number) => words.push(v | 0)
  const pushF32 = (v: number) => {
    floats.push({ idx: words.length, val: v })
    words.push(0)
  }

  // Header: "VSPM" (little-endian) + 2 surfaces
  pushU32(0x4d505356)
  pushU32(2)

  // Surface 0
  pushU32(2); pushU32(2); pushU32(s0Idx.length)
  for (const v of s0Pos) pushF32(v)
  for (const v of s0Norm) pushF32(v)
  for (const v of s0Idx) pushU32(v)

  // Surface 1 (triangle list, nw=0)
  pushU32(3); pushU32(0); pushU32(s1Idx.length)
  for (const v of s1Pos) pushF32(v)
  for (const v of s1Norm) pushF32(v)
  for (const v of s1Idx) pushU32(v)

  // Feature lines
  pushU32(features.length / 3)
  for (const v of features) pushF32(v)

  // Surface parts (tag colors + NGon edges)
  pushU32(2)
  // Part 0: no color (r = -1), no edges
  pushF32(-1); pushF32(0); pushF32(0); pushU32(0)
  // Part 1: RGB=(0.25, 0.5, 0.75), 2 edge points
  pushF32(0.25); pushF32(0.5); pushF32(0.75); pushU32(s1Edges.length / 3)
  for (const v of s1Edges) pushF32(v)

  // Surface flags (bit 0 = disk)
  pushU32(2)
  pushU32(0)
  pushU32(1)

  // Surface copies (original + mirrored copy)
  pushU32(2)
  pushI32(0); pushU32(0); pushU32(2)
  for (const v of identityMat) pushF32(v)
  pushI32(-1); pushU32(0); pushU32(0)
  for (const v of mirrorYMat) pushF32(v)

  const buf = new ArrayBuffer(words.length * 4)
  const dv = new DataView(buf)
  for (let i = 0; i < words.length; i++) dv.setUint32(i * 4, words[i], true)
  for (const { idx, val } of floats) dv.setFloat32(idx * 4, val, true)
  return buf
}

describe('VSPM binary mesh codec', () => {
  it('decodes grids, triangle lists, features, tag colors/edges, disk flags, and symmetric copies', () => {
    const meshes = decodeMesh(buildVspmFixture())
    expect(meshes).toHaveLength(2)

    expect(meshes[0].nu).toBe(2)
    expect(meshes[0].nw).toBe(2)
    expect(Array.from(meshes[0].positions)).toEqual([0, 0, 0, 1, 0, 0, 0, 1, 0, 1, 1, 0])
    expect(Array.from(meshes[0].indices)).toEqual([0, 1, 2, 1, 3, 2])
    expect(meshes[0].color).toBeUndefined()
    expect(meshes[0].edges).toBeUndefined()
    expect(meshes[0].disk).toBeUndefined()

    expect(meshes[1].nu).toBe(3)
    expect(meshes[1].nw).toBe(0)
    expect(meshes[1].color).toEqual([0.25, 0.5, 0.75])
    expect(Array.from(meshes[1].edges ?? [])).toEqual([2, 0, 0, 3, 0, 0])
    expect(meshes[1].disk).toBe(true)

    expect(Array.from(meshes.features ?? [])).toEqual([0, 0, 0, 1, 1, 0])
    expect(meshes.copies).toHaveLength(2)
    expect(meshes.copies?.[0].drawn).toBe(0)
    expect(meshes.copies?.[1].drawn).toBe(-1)
    expect(meshes.copies?.[1].original).toBe(0)
    expect(meshes.copies?.[1].transform[5]).toBe(-1)
  })

  it('generates u/w grid line indices and triangle edge indices accurately', () => {
    expect(Array.from(gridLineIndices(2, 2))).toEqual([0, 1, 2, 3, 0, 2, 1, 3])
    expect(Array.from(gridLineIndices(3, 0))).toEqual([0, 1, 1, 2, 2, 0])
  })

  it('rejects payloads with invalid magic bytes', () => {
    const bad = new ArrayBuffer(16)
    new DataView(bad).setUint32(0, 0x12345678, true)
    expect(() => decodeMesh(bad)).toThrow(/bad mesh payload/i)
  })
})
