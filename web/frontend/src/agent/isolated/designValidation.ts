import type { Model, ModelQueries } from './model'
import type { Measurements } from './measurements'
import type { DesignSurface, IsolatedDesignResult, WorkerRequest } from './types'
import type { DesignBuildState } from './designState'
import type { DesignResolution } from './designResolution'
import { finite } from './utils'
export async function validateDesign(
  model: ModelQueries,
  measurements: Measurements,
  state: DesignBuildState,
  resolution: DesignResolution,
  converted: string[],
  request: WorkerRequest,
) {
  const { call, getParm, getParms, parameterIds } = model
  const { collectGeometryMeshes, measurePlanform, measureTotals } = measurements
  const { ids, checks, airfoilChecks, readback, geometryNames } = state
  const { sectionId } = resolution
  // A later operation or a driver may legitimately rewrite an earlier write.
  // Report the drift; the caller reconciles instead of losing the whole build.
  const drifted: {
    name: string
    requested: number
    effective: number | null
  }[] = []
  for (const check of checks) {
    const value = await getParm(check.id)
      .then((parameter) => parameter.value)
      .catch(() => null)
    if (
      value === null ||
      Math.abs(value - check.value) > 1e-9 * Math.max(1, Math.abs(check.value))
    ) {
      drifted.push({
        name: check.name,
        requested: check.value,
        effective: value,
      })
    }
  }
  const airfoilDrift: {
    geometry_id: string
    section_index: number
    effective_shape: number
  }[] = []
  for (const airfoil of airfoilChecks) {
    const shape = await call<number>(
      'liveXSecShape',
      await sectionId(airfoil.geometry, airfoil.section),
    ).catch(() => NaN)
    if (shape !== airfoil.shape)
      airfoilDrift.push({
        geometry_id: airfoil.geometry,
        section_index: airfoil.section.section_index,
        effective_shape: shape,
      })
  }
  const display = 'display' in request && request.display ? await collectGeometryMeshes(true) : undefined
  const path = '/work/candidate.vsp3'
  await call('snapshot', path)
  // These are measured geometry diagnostics, not shape or size requirements.
  const warnings: string[] = []
  for (const geom of (await call<Model>('model')).geoms) {
    if (!/fuselage/i.test(geom.type)) continue
    try {
      const rows = await getParms((await parameterIds(geom.id)))
      const length = rows.find((row) => row.name === 'Length')?.value ?? 0
      const surfaces = await call<DesignSurface[]>('geomXSecs', geom.id)
      let widest = 0
      for (const surface of surfaces) {
        for (const xsec of surface.xsecs) {
          const [width, height] = await Promise.all([
            call<number>('liveXSecWidth', xsec),
            call<number>('liveXSecHeight', xsec),
          ])
          widest = Math.max(widest, width, height)
        }
      }
      if (length > 0 && widest > 0) {
        const fineness = length / widest
        if (fineness < 5) {
          warnings.push(
            `${geom.name}: fineness ratio ${fineness.toFixed(2)} ` +
              `(native Length ${length} / largest section width or height ${widest}; same model units).`,
          )
        }
      }
    } catch {
      /* a body without readable sections is reported elsewhere */
    }
  }
  let planform: NonNullable<IsolatedDesignResult['planform']> = []
  let totals: NonNullable<IsolatedDesignResult['totals']> = []
  try {
    planform = await measurePlanform()
  } catch {
    /* optional native readback */
  }
  try {
    totals = await measureTotals()
  } catch {
    /* optional native readback */
  }
  // Compare the final native parameter to the actual requested value (including
  // relative writes), not to a projected mesh span that changes with placement.
  const requestedSpans = new Map<string, { geometryId: string; value: number }>()
  for (const op of readback) {
    if (op.kind !== 'set_parameter' || op.section_id || !op.geometry_id || !ids.has(op.geometry_id))
      continue
    for (const parm of op.parameters ?? []) {
      if (parm.name === 'TotalSpan' && finite(parm.requested)) {
        requestedSpans.set(parm.parameter_ref, {
          geometryId: op.geometry_id,
          value: parm.requested,
        })
      }
    }
  }
  for (const [id, { geometryId, value }] of requestedSpans) {
    const actual = await getParm(id)
      .then((parm) => parm.value)
      .catch(() => null)
    if (!finite(actual) || !(value > 0)) continue
    const relativeError = (actual - value) / value
    if (Math.abs(relativeError) > 0.02) {
      warnings.push(
        `${geometryNames.get(geometryId) || geometryId}: final native TotalSpan ${actual} differs from ` +
          `the requested ${value} by ${(relativeError * 100).toFixed(1)}% (same model units).`,
      )
    }
  }
  // A positive world-box distance is evidence of separation, not a requirement
  // that parts must be joined. Missing boxes cannot prove separation from all parts.
  try {
    const bodies = (await call<Model>('model')).geoms
    const boxes = new Map<string, { min: number[]; max: number[] }>()
    for (const geom of bodies) {
      try {
        const [min, max] = await Promise.all([
          call<[number, number, number]>('liveGeomBBoxMin', geom.id, '1', 0),
          call<[number, number, number]>('liveGeomBBoxMax', geom.id, '1', 0),
        ])
        if (
          Array.isArray(min) &&
          Array.isArray(max) &&
          min.length === 3 &&
          max.length === 3 &&
          min.every((value, axis) => finite(value) && finite(max[axis]) && value <= max[axis])
        ) {
          boxes.set(geom.id, { min, max })
        }
      } catch {
        /* incomplete measurement */
      }
    }
    if (boxes.size === bodies.length && bodies.length > 1) {
      for (const geom of bodies) {
        const own = boxes.get(geom.id)!
        let nearest = Infinity
        for (const [id, box] of boxes) {
          if (id === geom.id) continue
          const gaps = own.min.map((min, axis) =>
            Math.max(0, min - box.max[axis], box.min[axis] - own.max[axis]),
          )
          nearest = Math.min(nearest, Math.hypot(...gaps))
        }
        if (nearest > 0 && Number.isFinite(nearest)) {
          warnings.push(
            `${geom.name}: its bounding box touches no other part ` +
              `(nearest box gap ${nearest.toPrecision(4)} in model units).`,
          )
        }
      }
    }
  } catch {
    /* the attachment check must never fail a build */
  }
  if (converted.length) {
    warnings.push(
      `${converted.length} width/height write(s) landed on POINT stations; those stations were ` +
        'converted to ellipses so the value could exist. Check the resulting profile is what you intended.',
    )
  }

  let configuration_counts: IsolatedDesignResult['configuration_counts']
  try {
    const advLinks = await call<string[]>('liveApi', 'GetAdvLinkNames', 'V0\x1f0;')
    if (Array.isArray(advLinks) && advLinks.length > 0) {
      configuration_counts = { geoms: ids.size, adv_links: advLinks.length }
    }
  } catch {
    /* optional AdvLink presence check */
  }

  return { path, drifted, airfoilDrift, display, warnings, planform, totals, configuration_counts }
}
