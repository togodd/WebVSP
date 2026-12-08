import { isAdvancedOperation, applyAdvancedOperation } from './advancedOperations'
import type { ModelQueries } from './model'
import type { DesignBuildState } from './designState'
import type { DesignResolution } from './designResolution'
import type { DesignOperation, DesignReadback } from './types'
import { finite, packet } from './utils'

type BasicOperation = Extract<
  DesignOperation,
  { kind: 'batch_set_parameters' | 'set_geom_set' | 'set_mass_props' | 'add_parm_link' }
>
const nativeKinds = new Set(['batch_set_parameters', 'set_geom_set', 'set_mass_props', 'add_parm_link'])
export function isNativeOperation(
  operation: DesignOperation,
): operation is BasicOperation | Parameters<typeof applyAdvancedOperation>[0] {
  return nativeKinds.has(operation.kind) || isAdvancedOperation(operation)
}

export async function applyNativeOperation(
  op: BasicOperation | Parameters<typeof applyAdvancedOperation>[0],
  model: ModelQueries,
  state: DesignBuildState,
  resolution: DesignResolution,
) {
  if (isAdvancedOperation(op)) return applyAdvancedOperation(op, model, state, resolution)
  const { call } = model
  const near = (a: number, b: number) => Math.abs(a - b) <= 1e-9 * Math.max(1, Math.abs(b))
  if (op.kind === 'add_parm_link') {
    const [source, destination] = await model.getParms([op.source, op.destination])
    if (!source || !destination || source.value === null || !destination.active || !finite(op.scale) || !finite(op.offset)) {
      throw new Error('Invalid native link')
    }
    const details = await call<{ source: string; target: string; scale: number; offset: number; actual: number }>(
      'addParmLink',
      packet(op.source, op.destination, op.scale, op.offset),
    )
    if (
      details.source !== op.source ||
      details.target !== op.destination ||
      !near(details.scale, op.scale) ||
      !near(details.offset, op.offset) ||
      !finite(details.actual) ||
      !near(details.actual, source.value * op.scale + op.offset)
    ) {
      throw new Error('Native link readback mismatch or target limits clamped the relation')
    }
    if (!finite(destination.value)) throw new Error('Missing pre-edit link target value')
    const parameters = [
      { parameter_ref: source.id, name: source.name, previous: source.value, requested: source.value, actual: source.value },
      {
        parameter_ref: destination.id,
        name: destination.name,
        previous: destination.value!,
        requested: source.value * op.scale + op.offset,
        actual: details.actual,
      },
    ]
    state.readback.push({ kind: op.kind, details, parameters })
    return
  }
  const id = resolution.targetId(op.target)
  if (op.kind === 'set_geom_set') {
    const count = await call<number>('liveNumSets')
    const names = await Promise.all(Array.from({ length: count }, (_, index) => call<string>('liveSetName', '', '', index)))
    const matches = names.flatMap((name, index) => (name === op.name ? [index] : []))
    if (matches.length > 1 || matches.some((index) => index < 3)) throw new Error('Use a unique native user set name')
    let index = op.set_index ?? matches[0]
    if (index === undefined && op.name && op.enabled) {
      for (let slot = 3; slot < count; slot++) {
        if (names[slot] === `Set_${slot - 3}` && !(await call<string[]>('liveGeomSetAtIndex', '', '', slot)).length) {
          index = slot
          break
        }
      }
    }
    if (index === undefined || !Number.isInteger(index) || index < 3 || index >= count || typeof op.enabled !== 'boolean') {
      throw new Error('No matching or unused native user set. Inspect the model sets before editing.')
    }
    if (matches.length && matches[0] !== index) throw new Error('Native set name belongs to another index')
    const previousMembers = await call<string[]>('liveGeomSetAtIndex', '', '', index)
    const previousName = names[index]
    const naming = op.name !== undefined && previousName !== op.name
    if (naming && (!op.enabled || previousMembers.length || previousName !== `Set_${index - 3}`)) {
      throw new Error('Set naming requires an unused default slot; the existing set will be preserved')
    }
    if (naming) await call('liveSetSetName', '', op.name, index)
    await call('liveSetSetFlag', id, op.enabled ? '1' : '0', index)
    const setName = await call<string>('liveSetName', '', '', index)
    if (op.name !== undefined && setName !== op.name) throw new Error('Native set name readback mismatch')
    const actual = await call<string[]>('liveGeomSetAtIndex', '', '', index)
    const expected = new Set(previousMembers)
    if (op.enabled) expected.add(id)
    else expected.delete(id)
    if (actual.length !== expected.size || actual.some((member) => !expected.has(member))) {
      throw new Error('Native geometry set membership differs')
    }
    state.readback.push({
      kind: op.kind,
      geometry_id: id,
      details: {
        set_index: index,
        enabled: actual.includes(id),
        name: setName,
        previous_enabled: previousMembers.includes(id),
        previous_name: previousName,
      },
    })
    return
  }

  let values: Record<string, number> = {}
  const details: Record<string, unknown> = {}
  if (op.kind === 'set_mass_props') {
    values = { ...op.properties }
    if (
      Object.keys(values).some(
        (name) =>
          !['Density', 'Mass_Area', 'Shell_Flag', 'PointMass', 'CGx', 'CGy', 'CGz', 'Ixx', 'Iyy', 'Izz', 'Ixy', 'Ixz', 'Iyz'].includes(
            name,
          ),
      )
    ) {
      throw new Error('Unknown native mass property')
    }
    details.units = 'Native model mass and length units; no density or equipment assumptions inferred'
  }
  const rows = await model.containerParms(id)
  let pairs: { parameter_ref: string; value: number }[]
  if (op.kind === 'batch_set_parameters') {
    pairs = op.values
    if (
      !Array.isArray(pairs) ||
      pairs.length < 1 ||
      pairs.length > 128 ||
      pairs.some((pair) => !rows.some((row) => row.id === pair.parameter_ref))
    ) {
      throw new Error('Batch parameter does not belong to the selected geometry')
    }
  } else {
    pairs = Object.entries(values).map(([name, value]) => {
      const matches = rows.filter((row) => row.name === name && row.groupName === 'Mass_Props')
      if (matches.length !== 1) throw new Error(`Native property ${name} is missing or ambiguous`)
      return { parameter_ref: matches[0].id, value }
    })
  }
  if (!pairs.length || pairs.length > 128 || pairs.some((pair) => !finite(pair.value))) {
    throw new Error('A bounded finite native parameter batch is required')
  }
  const unchanged = pairs.filter((pair) => rows.some((row) => row.id === pair.parameter_ref && row.value === pair.value))
  const writes = pairs.filter((pair) => !unchanged.includes(pair))
  const parameters = writes.length
    ? await call<NonNullable<DesignReadback['parameters']>>(
        'batchSetParms',
        packet(...writes.flatMap((pair) => [pair.parameter_ref, pair.value])),
      )
    : []
  for (const pair of unchanged) {
    const row = rows.find((row) => row.id === pair.parameter_ref)!
    parameters.push({ parameter_ref: row.id, name: row.name, previous: pair.value, requested: pair.value, actual: pair.value })
  }
  for (const pair of pairs) {
    const row = parameters.find((row) => row.parameter_ref === pair.parameter_ref)
    if (!row || !finite(row.actual)) throw new Error('Invalid native parameter batch readback')
    row.recomputed = !near(row.actual, pair.value)
    state.checks.push({ id: pair.parameter_ref, name: row.name, value: pair.value })
  }
  state.readback.push({ kind: op.kind, geometry_id: id, parameters, details })
}
