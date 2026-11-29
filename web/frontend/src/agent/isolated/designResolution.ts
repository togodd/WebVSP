import type { Model, ModelQueries } from './model'
import type { DesignStation, DesignSurface, DesignTarget } from './types'
import type { DesignBuildState } from './designState'
export function createDesignResolution(model: ModelQueries, state: DesignBuildState) {
  const { call } = model
  const { refs, ids, geometryNames } = state
  /** Where a raw id lives: a geometry, or a section inside one. */
  async function locateId(
    raw: string,
  ): Promise<{ geometry: string; section?: DesignStation } | null> {
    if (ids.has(raw)) return { geometry: raw }
    for (const geom of (await call<Model>('model')).geoms) {
      const surfaces = await call<DesignSurface[]>('geomXSecs', geom.id)
      for (let si = 0; si < surfaces.length; si += 1) {
        const xi = surfaces[si].xsecs.indexOf(raw)
        if (xi >= 0)
          return {
            geometry: geom.id,
            section: { surface_index: si, section_index: xi },
          }
      }
    }
    return null
  }

  const targetId = (target: DesignTarget) => {
    if ('name' in target) {
      const matches = [...geometryNames.entries()].filter(
        ([, name]) => name.toLowerCase() === String(target.name).toLowerCase(),
      )
      if (!matches.length)
        throw new Error(
          `No geometry named ${target.name}; available: ${[...geometryNames.values()].join(', ')}`,
        )
      if (matches.length !== 1)
        throw new Error(
          `Multiple geometries named ${target.name}; inspect their hierarchy and pass the confirmed geometry_id (matches: ${matches
            .slice(0, 12)
            .map(([id]) => id)
            .join(', ')})`,
        )
      return matches[0][0]
    }
    const id = 'geometry_id' in target ? target.geometry_id : refs.get(target.ref)
    if (!id || !ids.has(id)) {
      throw new Error(
        'Target geometry does not exist in this build; inspect the frozen model and use a confirmed geometry_id, ' +
          'or use a name only when it matches exactly one part.',
      )
    }
    return id
  }
  /** Confirm an ID still exists. Never recover a stale owner by another part's name. */
  async function recoverOwner(owner: string, isSection: boolean): Promise<string | null> {
    try {
      const { geoms } = await call<Model>('model')
      if (!isSection) {
        return geoms.some((geom) => geom.id === owner) ? owner : null
      }
      // A section: find which geometry lists it, then fall back to the same index.
      for (const geom of geoms) {
        const surfaces = await call<DesignSurface[]>('geomXSecs', geom.id)
        for (const surface of surfaces) {
          const index = surface.xsecs.indexOf(owner)
          if (index >= 0 && index < surface.xsecs.length) return owner
        }
      }
      return null
    } catch {
      return null
    }
  }

  const sectionId = async (id: string, section: DesignStation) => {
    const surfaces = await call<{ id: string; xsecs: string[] }[]>('geomXSecs', id)
    const xsecs = surfaces[section.surface_index]?.xsecs ?? []
    // Preserve explicit stations: wing station 0 is a ghost panel but its root
    // airfoil is real, and a fuselage's station 0 is its nose.
    const actual = xsecs[section.section_index]
    if (!actual) {
      throw new Error(
        `Cross-section ${section.section_index} does not exist; this part has ` +
          `${xsecs.length} section(s) on surface ${section.surface_index}`,
      )
    }
    return actual
  }

  return { locateId, targetId, recoverOwner, sectionId }
}
export type DesignResolution = ReturnType<typeof createDesignResolution>
