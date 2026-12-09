import type { ModelQueries } from './model'
import type { DesignBuildState } from './designState'
import type { DesignResolution } from './designResolution'
import { finite } from './utils'
import { createParameterSelector } from './parameterSelection'
export function createDesignParameters(
  model: ModelQueries,
  state: DesignBuildState,
  resolution: DesignResolution,
) {
  const { call, getParm, getParms } = model
  const { checks } = state

  /** Current value of one parameter, used to resolve a relative adjustment. */
  async function resolveCurrentValue(
    owner: string,
    isSection: boolean,
    selector: { parameter_ref: string } | { name: string; group?: string },
    geometryOwner?: string,
  ): Promise<number> {
    const ids = await call<string[]>(isSection ? 'xsecParmIDs' : 'geomParmIDs', owner).catch(
      async () => {
        if (!isSection)
          throw new Error('Cannot read the parameter catalogue for a relative adjustment')
        return await call<string[]>('geomParmIDs', geometryOwner ?? owner)
      },
    )
    const rows = await getParms(ids)
    const found =
      'name' in selector
        ? rows.find(
            (row) =>
              row.name === selector.name &&
              (!selector.group || row.group === selector.group || row.groupName === selector.group),
          )
        : rows.find((row) => row.id === selector.parameter_ref)
    if (!found || found.value === null) {
      throw new Error(
        `Cannot resolve a relative adjustment: ${'name' in selector ? selector.name : selector.parameter_ref} ` +
          'is not readable on this target; pass an absolute value instead.',
      )
    }
    return found.value
  }

  const unchanged: string[] = []
  const converted: string[] = []
  const selectParameter = createParameterSelector(model, resolution, converted)
  async function setParameter(
    owner: string,
    isSection: boolean,
    selector: { parameter_ref: string } | { name: string; group?: string },
    value: number,
    geometryOwner?: string,
  ) {
    const { id, paramIds } = await selectParameter(owner, isSection, selector, geometryOwner)
    const p = await getParm(id)
    if (p.name === 'Sym_Planar_Flag' && Math.round(value) === 1) {
      const targetGeom = geometryOwner ?? owner
      let gtype = ''
      try {
        gtype = String(await call<string>('liveGeomTypeName', targetGeom)).toUpperCase()
      } catch {
        // Ignore non-geom owners
      }
      if (gtype === 'WING' || (p.value !== null && Math.round(p.value) === 2)) {
        throw new Error(
          'Sym_Planar_Flag=1 is SYM_XY (vertical Z mirror), NOT left-right aircraft symmetry! ' +
            'Use Sym_Planar_Flag=2 (SYM_XZ) for left-right symmetry or 0 (SYM_NONE) for a single surface.',
        )
      }
    }
    // OpenVSP requires Sweep_Location != Sec_Sweep_Location (tolerance 0.001). A caller
    // that wants the sweep referenced at one end has no meaningful choice for the
    // other: move the partner to the opposite end instead of failing the build and
    // inviting an endless retry loop.
    let coAdjusted:
      | {
          parameter_ref: string
          name: string
          previous: number
          actual: number
          requested: number
          recomputed: boolean
        }
      | undefined
    if (p.name === 'Sweep_Location' || p.name === 'Sec_Sweep_Location') {
      const otherName = p.name === 'Sweep_Location' ? 'Sec_Sweep_Location' : 'Sweep_Location'
      const peers = await getParms(paramIds)
      const peer = peers.find((row) => row.name === otherName && row.container === p.container)
      if (peer && peer.value !== null && Math.abs(peer.value - value) < 0.001) {
        const partner = value >= 0.5 ? 0 : 1
        const moved = peer.value
        await call('liveParmSetUpdate', peer.id, '', partner)
        await call('liveUpdate')
        const after = await getParm(peer.id)
        coAdjusted = {
          parameter_ref: peer.id,
          name: peer.name,
          previous: moved,
          actual: after.value ?? partner,
          requested: partner,
          recomputed: false,
        }
      }
    }
    if (p.value !== null && Math.abs(p.value - value) <= 1e-9) unchanged.push(p.name)
    // PARM_TYPE: 4 limited-int, 5 not-equal, 6 power-int. The guarded setter rejects
    // these because their allowed set is not public; SetParmValUpdate runs OpenVSP's
    // own constraint logic, exactly as the desktop does.
    const constrained = typeof p.type === 'number' && (p.type === 4 || p.type === 5 || p.type === 6)
    if (constrained) {
      const updated = await call<number>('liveParmSetUpdate', id, '', value)
      await call('liveUpdate')
      const after = await getParm(id)
      const adjusted = {
        parameter_ref: id,
        name: after.name,
        previous: p.value ?? 0,
        actual: after.value ?? updated,
        requested: value,
        recomputed: Math.abs((after.value ?? value) - value) > 1e-9,
      }
      return [adjusted, ...(coAdjusted ? [coAdjusted] : [])]
    }
    if (p.lower !== null && p.upper !== null && p.lower === p.upper && value !== p.lower) {
      throw new Error(`${p.name} is fixed at ${p.lower}; it cannot be adjusted`)
    }
    if (
      !p.active ||
      !finite(p.value) ||
      !finite(value) ||
      (p.lower !== null && value < p.lower) ||
      (p.upper !== null && value > p.upper)
    ) {
      // Say which rule failed: "inactive" and "out of range" need different fixes.
      const reason = !p.active
        ? `${p.name} is inactive in this configuration — this axis is disabled for the current orientation ` +
          'mode. For a wing use X_Rel_Rotation / Z_Rel_Rotation (a 90° Z rotation makes a vertical surface), ' +
          'or inspect Abs_Or_Relitive_flag before changing the mode.'
        : !finite(value)
          ? `${p.name} needs a finite number, got ${String(value)}`
          : `${p.name} = ${value} is outside its native limits ${p.lower} … ${p.upper}`
      throw new Error(reason)
    }
    let actual: number
    try {
      const reply = await call<{ actual: number }>(
        isSection ? 'xsecSetParm' : 'geomSetParm',
        owner,
        id,
        value,
      )
      actual = reply.actual
    } catch (error) {
      const refusal = error as Error & { outcome?: string; actual?: unknown }
      if (
        refusal.outcome !== 'different' ||
        typeof refusal.actual !== 'number' ||
        !Number.isFinite(refusal.actual)
      )
        throw error
      // VSP recomputed the value from a driver; report it rather than aborting.
      actual = refusal.actual
    }
    // OpenVSP recomputes values that are derived from a driver (Taper/Area/Span, a
    // coupled chord, a fuselage section rule). That is not a failed write: report the
    // requested and effective values and let the caller decide, instead of aborting a
    // whole candidate and forcing blind rebuilds.
    // Native round-trips carry float noise: 99 can read back as 99.00000000000001.
    await call('liveUpdate')
    const same = Math.abs(actual - value) <= 1e-9 * Math.max(1, Math.abs(value))
    const recomputed = !same
    if (!recomputed) checks.push({ id, name: p.name, value })
    const written = {
      parameter_ref: id,
      name: p.name,
      group: p.group,
      groupName: p.groupName,
      container: p.container,
      previous: p.value,
      actual,
      requested: value,
      recomputed,
    }
    return [written, ...(coAdjusted ? [coAdjusted] : [])]
  }

  return { setParameter, resolveCurrentValue, unchanged, converted }
}
export type DesignParameters = ReturnType<typeof createDesignParameters>
