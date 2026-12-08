import type { ModelQueries } from './model'
import type { DesignBuildState } from './designState'
import type { DesignResolution } from './designResolution'
import type { DesignOperation } from './types'

type Advanced = Extract<DesignOperation, { kind: 'set_driver_group' }>
export const isAdvancedOperation = (op: DesignOperation): op is Advanced => op.kind === 'set_driver_group'

export async function applyAdvancedOperation(
  op: Advanced,
  model: ModelQueries,
  state: DesignBuildState,
  resolution: DesignResolution,
) {
  const { api, call } = model
  const id = resolution.targetId(op.target)
  if (
    op.drivers.length !== 3 ||
    new Set(op.drivers).size !== 3 ||
    op.drivers.some((value) => !Number.isInteger(value) || value < 0 || value > 7)
  ) {
    throw new Error('Three distinct native wing drivers are required')
  }
  const sections = await model.getSurfaces(id)
  if (op.section_index < 1 || op.section_index >= (sections[0]?.xsecs.length ?? 0)) {
    throw new Error('Unknown wing panel index')
  }
  const previous = await api<number[]>('GetDriverGroup', 'siVint', id, op.section_index)
  await api('SetDriverGroup', 'siiii', id, op.section_index, ...op.drivers)
  await call('liveUpdate')
  const actual = await api<number[]>('GetDriverGroup', 'siVint', id, op.section_index)
  if (actual.length !== 3 || actual.some((value, i) => value !== op.drivers[i])) {
    throw new Error('Native driver combination is invalid or was recomputed')
  }
  state.readback.push({
    kind: op.kind,
    geometry_id: id,
    details: { section_index: op.section_index, drivers: actual, previous_drivers: previous },
  })
}
