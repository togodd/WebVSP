// Approximate layout screen for the two style briefs. Names only join native
// readback with rendered bounds; they never establish a surface's function.
export function checkStyleLayout(tag, geometries, audit) {
  const wings = geometries.filter(g => /wing/i.test(g.type)).flatMap(g => {
    const matches = audit?.part_bounds?.filter(b => b.name === g.name)
    if (matches?.length !== 1) return []
    const { x, y, z } = matches[0]
    const p = g.parms
    const angle = (p.X_Rel_Rotation + p.Dihedral) * Math.PI / 180
    return [{ name: g.name, start: x[0], end: x[1], mid: (x[0] + x[1]) / 2, area: p.TotalArea, span: p.TotalSpan, width: y[1] - y[0],
      left: y[0], right: y[1], height: z[1] - z[0], mirror: (p.Sym_Planar_Flag & 2) !== 0,
      rise: Math.abs(Math.sin(angle)) }]
  })
  const flat = wings.filter(w => w.rise < Math.SQRT1_2 && w.left < 0 && w.right > 0)
    .sort((a, b) => b.area - a.area)
  const main = flat[0]
  const fins = wings.filter(w => w.mid > main?.mid && w.rise > Math.SQRT1_2 && w.height > 0)
  if (tag === 'style16') {
    return {
      singleFin: fins.length === 1 && !fins[0].mirror && fins[0].left <= 0 && fins[0].right >= 0,
      aftPlane: flat.slice(1).some(w => w.mid > main.mid && w.width > 0.15 * main.width),
    }
  }
  const mirrored = fins.length === 1 && fins[0].mirror && fins[0].left < 0 && fins[0].right > 0
  const paired = fins.length === 2 && fins.every(w => !w.mirror) &&
    fins.some(w => w.left > 0) && fins.some(w => w.right < 0)
  const dimensions = {}
  if (tag === 'blend20') {
    const bodies = new Set(geometries.filter(g => /fuselage|stack/i.test(g.type)).map(g => g.name))
    const body = audit?.part_bounds?.filter(b => bodies.has(b.name))
      .sort((a, b) => (b.x[1] - b.x[0]) - (a.x[1] - a.x[0]))[0]
    dimensions.bodyLength = !!body && Math.abs(body.x[1] - body.x[0] - 19) < 0.05
    dimensions.wingSpan = !!main && Math.abs(main.span - 13) < 0.05
    const forward = flat.slice(1).filter(w => body &&
      w.mid < main.start && w.end < main.mid && w.left < body.y[0] && w.right > body.y[1])
    dimensions.forePlaneBeyondBody = forward.length > 0
    dimensions.forePlaneExposed = forward.some(w => audit?.top_surface?.exposure.some(p =>
      p.name === w.name && p.left >= 4 && p.right >= 4 && p.visible >= 0.05 * p.projected))
  }
  return {
    ...dimensions,
    twinFins: (mirrored || paired) && fins.every(w => w.rise < 0.9999),
    forePlane: flat.slice(1).some(w => w.mid < main.mid && w.width > 0.15 * main.width),
  }
}
