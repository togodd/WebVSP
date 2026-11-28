export interface WingPlanform {
  /** Sum of the per-surface projected spans along model Y (Z if vertical), in native units. */
  span: number
  /** X-projected root and tip chords, in native model units. */
  rootChord: number
  tipChord: number
  /** Root-to-tip secant angles, in degrees, positive for edges running aft outboard. */
  leSweep: number
  teSweep: number
  /** A descriptive label, not a test of whether the model meets a design requirement. */
  shape: 'delta' | 'swept' | 'tapered' | 'rectangular' | 'vertical' | 'unknown'
  vertical: boolean
}

/**
 * Measure the root-to-tip U grids of an OpenVSP WING (one per symmetry copy).
 * Keep runtime dependencies inside this function: it is serialized into the worker.
 */
export function measureWingPlanform(
  mesh: Uint8Array,
  /** Native SectTess_U values for the physical panels; station 0 is not a panel. */
  panelRows: readonly number[],
  /** Native CapUMinTess if the respective end cap was requested, 0 otherwise. */
  rootCapRows: number,
  tipCapRows: number,
): WingPlanform | undefined {
  const view = new DataView(mesh.buffer, mesh.byteOffset, mesh.byteLength)
  if (view.byteLength < 8 || view.getUint32(0, false) !== 0x5653504d) return // VSPM
  if (!panelRows.length || panelRows.some(n => !Number.isInteger(n) || n < 2)) return
  const uncappedRows = panelRows.reduce((sum, n) => sum + n - 1, 1)
  const count = view.getUint32(4, true)
  const sides: WingPlanform[] = []
  let offset = 8
  let projectedSpan = 0
  let spanAxis: 'y' | 'z' | undefined
  for (let i = 0; i < count; ++i) {
    if (offset + 12 > view.byteLength) return
    const nu = view.getUint32(offset, true), nw = view.getUint32(offset + 4, true)
    const nidx = view.getUint32(offset + 8, true)
    offset += 12
    const start = offset
    offset += nu * nw * 24 + nidx * 4
    if (nw < 2 || offset > view.byteLength) return

    // Each cap contributes CapUMinTess - 1 U rows; the remaining grids share their
    // boundary rows. If the requested caps don't explain the grid, don't guess which
    // end is really capped (which could make a rounded cap look like a point tip).
    const capOffsets = (rows: number) => rows >= 2 ? [0, rows - 1] : [0]
    const candidates = capOffsets(rootCapRows).filter(root =>
      capOffsets(tipCapRows).some(tip => root + uncappedRows + tip === nu))
    if (candidates.length !== 1) return
    const rootIndex = candidates[0]

    function station(index: number) {
      let le = Infinity, te = -Infinity
      let leY = 0, leZ = 0, teY = 0, teZ = 0
      for (let w = 0; w < nw; ++w) {
        const pos = start + (index * nw + w) * 12
        const x = view.getFloat32(pos, true), y = view.getFloat32(pos + 4, true), z = view.getFloat32(pos + 8, true)
        if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(z)) return
        if (x < le) { le = x; leY = y; leZ = z }
        if (x > te) { te = x; teY = y; teZ = z }
      }
      return { le, te, y: (leY + teY) / 2, z: (leZ + teZ) / 2 }
    }
    const root = station(rootIndex), tip = station(rootIndex + uncappedRows - 1)
    if (!root || !tip || !(root.te > root.le)) return
    const dy = tip.y - root.y, dz = tip.z - root.z
    // A near-vertical surface does not have a useful XY planform. Return its XZ
    // projection instead, detected from span direction rather than a name/relative rotation.
    const vertical = Math.abs(dy) <= Math.tan(5 * Math.PI / 180) * Math.abs(dz)
    const axis = vertical ? 'z' : 'y'
    if (spanAxis && spanAxis !== axis) return // copies don't share a projection plane
    spanAxis = axis
    const span = Math.abs(tip[axis] - root[axis])
    if (!(span > 0)) return
    const sweep = (dx: number, run: number) => Math.atan2(dx, run) * 180 / Math.PI
    const rootChord = root.te - root.le, tipChord = tip.te - tip.le
    const leSweep = sweep(tip.le - root.le, span), teSweep = sweep(tip.te - root.te, span)

    // Check the measured edges over the whole set of uncapped U stations, not just
    // the endpoint secants (a cranked trailing edge can have a zero net sweep).
    const straightToleranceDeg = 5
    let straightLe = true, straightTe = true, monotone = true
    let min = root[axis], max = root[axis]
    let previous = root
    const direction = Math.sign(tip[axis] - root[axis])
    for (let row = rootIndex + 1; row < rootIndex + uncappedRows; ++row) {
      const current = station(row)
      if (!current) return
      const run = (current[axis] - previous[axis]) * direction
      if (!(run > 0)) monotone = false
      if (Math.abs(sweep(current.le - previous.le, run)) > straightToleranceDeg) straightLe = false
      if (Math.abs(sweep(current.te - previous.te, run)) > straightToleranceDeg) straightTe = false
      previous = current
      min = Math.min(min, current[axis])
      max = Math.max(max, current[axis])
    }
    projectedSpan += max - min
    const ratio = tipChord / rootChord
    // These dimensionless bounds deliberately identify a narrow, near-straight-TE
    // delta family. A straight TE alone also occurs on a rectangular or tapered wing.
    const shape = vertical ? 'vertical' : !monotone ? 'unknown'
      : straightTe && ratio <= 0.2 && leSweep > straightToleranceDeg ? 'delta'
        : straightLe && straightTe && ratio >= 0.95 && ratio <= 1.05 ? 'rectangular'
          : Math.abs(leSweep) >= 15 && Math.abs(teSweep) >= 15 && Math.sign(leSweep) === Math.sign(teSweep) ? 'swept'
            : ratio < 0.95 ? 'tapered' : 'unknown'
    sides.push({ span, rootChord, tipChord, leSweep, teSweep, shape, vertical })
  }
  if (!sides.length) return
  // Native WING grids are ordered original first, then symmetry copies. Keep one
  // coherent pair of root/tip measurements; a shared label requires agreement.
  // Sum individual projected spans, rather than counting the gap between copies
  // when an offset wing is mirrored about a fixed model plane.
  const original = sides[0]
  return { ...original, span: projectedSpan,
    shape: sides.every(side => side.shape === original.shape) ? original.shape : 'unknown' }
}
