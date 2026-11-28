import { describe, expect, it } from 'vitest'
import { measureWingPlanform } from './wingPlanform'

type Point = [x: number, y: number, z: number]
type Row = [Point, Point]
const section = (y: number, le: number, te: number, z = 0): Row => [[le, y, z], [te, y, z]]
const mirror = (wing: Row[]): Row[] => wing.map(row => row.map(([x, y, z]) => [x, -y, z]) as Row)
const translate = (wing: Row[], dy: number): Row[] => wing.map(row => row.map(([x, y, z]) => [x, y + dy, z]) as Row)

function vspm(...surfaces: Row[][]) {
  // Real VSPM surface layout: positions, then normals, then indices. Only the
  // positions are used but nonzero index counts exercise stepping between surfaces.
  const bytes = new Uint8Array(8 + surfaces.reduce((n, rows) => n + 12 + rows.length * 48 + (rows.length - 1) * 24, 0))
  const view = new DataView(bytes.buffer)
  view.setUint32(0, 0x5653504d)
  view.setUint32(4, surfaces.length, true)
  let offset = 8
  for (const rows of surfaces) {
    const indices = (rows.length - 1) * 6
    view.setUint32(offset, rows.length, true)
    view.setUint32(offset + 4, 2, true)
    view.setUint32(offset + 8, indices, true)
    offset += 12
    for (const value of rows.flat(2)) {
      view.setFloat32(offset, value, true)
      offset += 4
    }
    offset += rows.length * 24 + indices * 4
  }
  return bytes
}

const measure = (...surfaces: Row[][]) => measureWingPlanform(vspm(...surfaces), [surfaces[0].length], 0, 0)
const deg = (radians: number) => radians * 180 / Math.PI

describe('native wing planform', () => {
  const rectangular = [section(0, 0, 1), section(1, 0, 1)]
  const swept = [section(0, 0, 1), section(1, 1, 2)]
  const tapered = [section(0, 0, 1), section(1, 0.5, 1)]
  const delta = [section(0, 0, 1), section(1, 0.875, 1)]

  it('does not mistake parallel unswept edges for a delta, at any lateral origin', () => {
    const mirrored = mirror(rectangular)
    const expected = { span: 2, rootChord: 1, tipChord: 1, leSweep: 0, teSweep: 0, shape: 'rectangular', vertical: false }
    expect(measure(rectangular, mirrored)).toEqual(expected)
    expect(measure(translate(rectangular, 10), translate(mirrored, 10))).toEqual(expected)
    // OpenVSP may also mirror the translated original about a fixed world plane.
    expect(measure(translate(rectangular, 10), translate(mirrored, -10))).toEqual(expected)
  })

  it('uses the actual root-to-tip run on one-sided and reflected wings', () => {
    const expected = { span: 1, rootChord: 1, tipChord: 1, leSweep: 45, teSweep: 45, shape: 'swept', vertical: false }
    expect(measure(translate(swept, 10))).toEqual(expected)
    expect(measure(translate(mirror(swept), -10))).toEqual(expected)
    expect(measure(swept, mirror(swept))).toEqual({ ...expected, span: 2 })
  })

  it('distinguishes moderate taper and strong aft taper with a straight TE', () => {
    expect(measure(tapered)).toMatchObject({ shape: 'tapered', teSweep: 0, tipChord: 0.5 })
    expect(measure(delta)).toMatchObject({ shape: 'delta', teSweep: 0, tipChord: 0.125 })
    expect(measure(delta)?.leSweep).toBeCloseTo(deg(Math.atan(0.875)))
    expect(measure([section(0, 0, 1), section(1, 1, 1)])).toMatchObject({ shape: 'delta', tipChord: 0 })
  })

  it('does not treat a cranked TE with zero net sweep as straight', () => {
    expect(measure([section(0, 0, 1), section(0.5, 0.375, 1.25), section(1, 0.875, 1)]))
      .toMatchObject({ shape: 'tapered', teSweep: 0, tipChord: 0.125 })
  })

  it('measures actual stations, excluding the tessellated points on rounded caps', () => {
    const rounded = vspm([section(-0.25, 0.5, 0.5), ...rectangular, section(1.25, 0.5, 0.5)])
    expect(measureWingPlanform(rounded, [2], 2, 2)).toEqual(measure(rectangular))
    // A cap can fail to build. An unresolved choice of which end failed must not
    // produce bogus chord data or a spurious point tip.
    expect(measureWingPlanform(vspm([section(-0.25, 0.5, 0.5), ...rectangular]), [2], 2, 2)).toBeUndefined()
  })

  it('uses native projected dimensions and recognizes a vertical surface from its vertices', () => {
    const vertical = [section(10, 0, 1, 0), section(10, 1, 2, 2)]
    expect(measure(vertical)).toMatchObject({ span: 2, rootChord: 1, tipChord: 1, shape: 'vertical', vertical: true })
    expect(measure(vertical)?.leSweep).toBeCloseTo(deg(Math.atan(0.5)))
  })

  it('rejects a truncated mesh and has no module dependencies when serialized', () => {
    const bytes = vspm(rectangular)
    expect(measureWingPlanform(bytes.subarray(0, bytes.length - 1), [2], 0, 0)).toBeUndefined()
    const fromWorkerSource = new Function(`return (${measureWingPlanform.toString()})`)() as typeof measureWingPlanform
    expect(fromWorkerSource(bytes, [2], 0, 0)).toEqual(measure(rectangular))
  })
})
