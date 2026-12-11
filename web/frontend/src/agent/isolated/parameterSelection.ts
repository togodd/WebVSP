import type { ModelQueries } from './model'
import type { DesignSurface } from './types'
import type { DesignResolution } from './designResolution'
export function createParameterSelector(
  model: ModelQueries,
  resolution: DesignResolution,
  converted: string[],
) {
  const { call, getParms } = model
  const { recoverOwner } = resolution
  return async function selectParameter(
    owner: string,
    isSection: boolean,
    selector: { parameter_ref: string } | { name: string; group?: string },
    geometryOwner?: string,
  ): Promise<{ id: string; paramIds: string[] }> {
    const readIds = (target: string) =>
      call<string[]>(isSection ? 'xsecParmIDs' : 'geomParmIDs', target)
    let paramIds: string[]
    try {
      paramIds = await readIds(owner)
    } catch (error) {
      // Check whether the same owner is still present before trying its catalogue again.
      const detail = error instanceof Error ? error.message : String(error)
      const recovered = await recoverOwner(owner, isSection)
      if (!recovered) {
        throw new Error(
          `${detail} — this identifier is not part of the current build. ` +
            'Inspect the candidate again and confirm the current geometry and station; do not switch to a similarly named part.',
        )
      }
      paramIds = await readIds(recovered)
    }
    // A POINT station has no width or height. Asking for one means "this station
    // should be an ellipse": convert it here instead of failing and inviting a retry.
    if (
      isSection &&
      'name' in selector &&
      /^(Ellipse_Width|Ellipse_Height|Circle_Diameter|Diameter)$/.test(selector.name)
    ) {
      const present = await getParms(paramIds).then((rows) =>
        rows.some((row) => row.name === selector.name),
      )
      const shape = await call<number>('liveXSecShape', owner).catch(() => -1)
      if (!present && shape === 0) {
        await call('liveChangeXSecShape', owner, '2')
        await call('liveUpdate')
        paramIds = await readIds(owner)
        converted.push(selector.name)
      }
    }
    let id: string | undefined
    if ('parameter_ref' in selector) {
      if (paramIds.includes(selector.parameter_ref)) id = selector.parameter_ref
    } else {
      const parms = await getParms(paramIds)
      const group = selector.group
      const matches = parms.filter(
        (p) => p.name === selector.name && (!group || p.group === group || p.groupName === group),
      )
      if (!matches.length && group) {
        const sameName = parms.filter(p => p.name === selector.name)
        if (sameName.length) throw new Error(
          `${selector.name} exists in native group(s) ${[...new Set(sameName.map(p=>p.groupName || p.group))].join(', ')}, not ${group}. ` +
          'Use its exact native parameter_ref or the reported group.',
        )
      }
      if (matches.length > 1) {
        // Two different ambiguities, two different fixes: the same name in several
        // groups (pass group) versus one group with a copy per station (pass section).
        const groups = [...new Set(matches.map((item) => item.groupName || item.group))]
        if (groups.length > 1) {
          throw new Error(
            `${selector.name} exists in several native groups (${groups.join(', ')}); ` +
              `pass an exact group or section selector`,
          )
        }
        const surfaces = isSection ? [] : await call<DesignSurface[]>('geomXSecs', owner)
        const where = new Map<string, string>()
        surfaces.forEach((surface, si) =>
          surface.xsecs.forEach((xsec, xi) => where.set(xsec, `surface ${si}, section ${xi}`)),
        )
        const spots = matches
          .map((item) => where.get(item.container) ?? 'unknown station')
          .join('; ')
        throw new Error(
          `${selector.name} is defined per section (${spots}); ` +
            'pass section {surface_index, section_index}, not group.',
        )
      }
      id = matches[0]?.id
    }
    if (!id) {
      // Tell the caller whether the name lives on the geometry or per section; that is
      // the difference between "wrong section" and "wrong name". A geometry id and a
      // section id are not interchangeable, so each branch reads the right catalogue.
      const otherIds: string[] = isSection
        ? await call<string[]>('geomParmIDs', geometryOwner ?? owner)
        : await (async () => {
            const geometry = geometryOwner ?? owner
            const surfaces = await call<DesignSurface[]>('geomXSecs', geometry)
            const found: string[] = []
            for (const surface of surfaces) {
              for (const xsec of surface.xsecs) {
                found.push(...(await call<string[]>('xsecParmIDs', xsec)))
              }
            }
            return found
          })()
      const other =
        'name' in selector
          ? (await getParms(otherIds)).find((p) => p.name === selector.name)
          : (await getParms(otherIds)).find((p) => p.id === selector.parameter_ref)
      // geomParmIDs also lists parameters that belong to nested stations, so finding
      // the name there does not prove it is geometry-level: check the owner container.
      const geometryId = geometryOwner ?? owner
      if (other && other.container !== geometryId) {
        throw new Error(
          `${other.name} belongs to a station (container ${other.container}), not to ${geometryId}: ` +
            'the station you addressed does not have it. On a fuselage the end stations are POINT and have no ' +
            'width or height — convert the station first with set_section_shape (shape 2) and then set the value.',
        )
      }
      if (other) {
        throw new Error(
          `${other.name} is a ${isSection ? 'geometry-level' : 'section-level'} parameter; ` +
            `${isSection ? 'drop the section' : 'add the section index'} (group ${other.groupName})`,
        )
      }
      if (
        isSection &&
        /^Ellipse_|^Circle_|^Diameter$/.test('name' in selector ? selector.name : '')
      ) {
        // A point station has no width or height: it must become an ellipse first.
        throw new Error(
          `${'name' in selector ? selector.name : 'This parameter'} does not exist on this station; ` +
            'a POINT station has no width or height. Change its shape to an ellipse first ' +
            'Use set_section_shape {surface_index, section_index, shape: 2} for an ellipse first.',
        )
      }
      // Name what was asked for and where: an unnamed parameter cannot be fixed.
      const askedName = 'name' in selector ? selector.name : selector.parameter_ref
      const where = isSection ? 'this section' : 'this geometry'
      const names = [...new Set((await getParms(paramIds)).map((p) => p.name))]
      const sample = names.slice(0, 12)
      // A near miss is the usual reason a name does not exist: point at it.
      const distance = (left: string, right: string) => {
        const a = left.toLowerCase()
        const b = right.toLowerCase()
        const rows = Array.from({ length: a.length + 1 }, (_, i) => [i])
        for (let j = 1; j <= b.length; j += 1) rows[0][j] = j
        for (let i = 1; i <= a.length; i += 1) {
          for (let j = 1; j <= b.length; j += 1) {
            rows[i][j] = Math.min(
              rows[i - 1][j] + 1,
              rows[i][j - 1] + 1,
              rows[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1),
            )
          }
        }
        return rows[a.length][b.length]
      }
      // Names a caller reaches for that this build spells differently.
      const synonyms: Record<string, string> = {
        symmetry: 'Sym_Planar_Flag',
        symmetryflag: 'Sym_Planar_Flag',
        symmetric: 'Sym_Planar_Flag',
        max_width: 'Diameter',
        maxwidth: 'Diameter',
        width: 'Ellipse_Width',
        height: 'Ellipse_Height',
        thickness: 'ThickChord',
        area: 'TotalArea',
        sweep_angle: 'Sweep',
        dihedral_angle: 'Dihedral',
      }
      const equivalent =
        synonyms[
          String(askedName)
            .toLowerCase()
            .replace(/[^a-z0-9_]/g, '')
        ]
      if (equivalent && names.includes(equivalent)) {
        throw new Error(
          `${askedName} does not exist here; the equivalent parameter in this model is ${equivalent}. ` +
            'Write that name (and its group) instead of retrying the old one.',
        )
      }
      const closest = names
        .map((name) => ({ name, score: distance(name, askedName) }))
        .filter((item) => item.score <= Math.max(2, Math.floor(askedName.length / 3)))
        .sort((left, right) => left.score - right.score)[0]
      throw new Error(
        `${askedName} does not exist on ${where}. ` +
          (closest ? `Closest available name: ${closest.name}. ` : '') +
          (sample.length ? `Available here: ${sample.join(', ')}. ` : '') +
          'Inspect valid parameter names on the snapshot via run_python(runtime="vsp", snapshot_ref=...) instead of guessing names.',
      )
    }
    return { id, paramIds }
  }
}
