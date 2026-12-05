import type { ModelQueries } from './model'
import { finite, near } from './utils'

/** Apply and verify a geometry Mode once, before setting up a disposable solve. */
export async function useGeometryMode(model: ModelQueries, container: string, requested?: string,
  geomSetOverride?: number, thinSetOverride?: number) {
  const { call, api, settingParm } = model
  const flag = await settingParm(container, 'UseMode')
  if (!requested && !flag.value) return undefined
  if (geomSetOverride !== undefined || thinSetOverride !== undefined)
    throw new Error('Geometry Mode supplies both sets. Remove GeomSet and ThinGeomSet overrides.')
  const id = requested ?? await call<string>('liveVSPAEROMode')
  if (!(await api<string[]>('GetAllModes', 'V0')).includes(id))
    throw new Error('The frozen model has no matching VSPAERO geometry Mode.')
  async function setIndex(name: string) {
    const parm = await call<string>('liveParmFind', id, `Sets\x1f${name}`)
    if (!parm) throw new Error(`Mode has no native ${name} parameter`)
    const { value } = await model.getParm(parm)
    if (value === null || !Number.isInteger(value)) throw new Error(`Invalid Mode ${name}`)
    return value
  }
  const [geomSet, thinGeomSet, groups, variants] = await Promise.all([
    setIndex('NormalSet'), setIndex('DegenSet'),
    api<string[]>('ModeGetAllGroups', 'Vs', id), api<string[]>('ModeGetAllSettings', 'Vs', id),
  ])
  if (groups.length !== variants.length || groups.length > 32)
    throw new Error('Mode preset bindings are incomplete or exceed the analysis bound.')
  const expected = new Map<string, number>()
  for (const [index, group] of groups.entries()) {
    const setting = variants[index]
    if (!(await api<string[]>('GetVarPresetSettings', 'Vs', group)).includes(setting))
      throw new Error('Mode references a missing preset setting.')
    const parms = await api<string[]>('GetVarPresetParmIDs', 'Vs', group)
    if (parms.length > 128) throw new Error('Mode preset has too many parameters.')
    for (const parm of parms) {
      const value = await api<number>('GetVarPresetParmVal', 'sssD', group, setting, parm)
      if (!finite(value) || (expected.has(parm) && !near(value, expected.get(parm)!, 1e-9)))
        throw new Error(`Mode presets disagree or are invalid at parameter ${parm}.`)
      expected.set(parm, value)
    }
  }
  await api('ApplyModeSettings', 's', id)
  await call('liveUpdate')
  for (const parm of await model.getParms([...expected.keys()])) {
    if (!finite(parm.value) || !near(parm.value, expected.get(parm.id)!, 1e-8))
      throw new Error(`OpenVSP did not apply Mode preset parameter ${parm.name}.`)
  }
  // Use the measured sets in both native phases. A second Mode application
  // would be able to overwrite the validated flow and reference settings.
  const disabled = await call<number>('liveParmSet', container, 'VSPAERO\x1fUseMode', 0)
  if (disabled !== 0) throw new Error('OpenVSP did not confirm explicit set selection.')
  return { id, name: await api<string>('GetModeName', 'S', id), geomSet, thinGeomSet,
    presets: Object.fromEntries(groups.map((group, index) => [group, variants[index]])) }
}
