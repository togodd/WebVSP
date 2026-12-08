import { applyParameterOperation } from './parameterOperation'
import type { Model, ModelQueries } from './model'
import type { DesignOperation } from './types'
import type { DesignBuildState } from './designState'
import type { DesignResolution } from './designResolution'
import type { DesignParameters } from './designParameters'
import { isNativeOperation, applyNativeOperation } from './nativeOperations'
import type { VspModule } from './engineTypes'

export async function applyDesignOperations(
  operations: DesignOperation[],
  model: ModelQueries,
  state: DesignBuildState,
  resolution: DesignResolution,
  parameters: DesignParameters,
  _fs?: VspModule['FS'],
) {
  void _fs
  const { call, parameterIds } = model
  const { readback, geometryNames } = state
  const { targetId } = resolution
  const resolutionErrors: string[] = []

  async function parameterOwner(parameterRef: string): Promise<string> {
    const { geoms } = await call<Model>('model')
    for (const geometry of geoms) {
      if ((await parameterIds(geometry.id)).includes(parameterRef)) return geometry.id
    }
    throw new Error(`Parameter ${parameterRef} does not belong to any geometry in the frozen model`)
  }

  for (const [operationIndex, op] of operations.entries()) {
    try {
      if (isNativeOperation(op)) {
        await applyNativeOperation(op, model, state, resolution)
      } else if (op.kind === 'set_container_parameter') {
        if ((op.container_id === undefined) === (op.container_name === undefined) || !Number.isFinite(op.value)) {
          throw new Error('A finite value and exactly one container selector are required')
        }
        const id = op.container_id ?? (await model.containerId(op.container_name!))
        const rows = await model.containerParms(id)
        const matches = rows.filter((p) =>
          'parameter_ref' in op.parameter
            ? p.id === op.parameter.parameter_ref
            : p.name === op.parameter.name &&
              (!op.parameter.group || p.groupName === op.parameter.group || p.group === op.parameter.group),
        )
        if (matches.length !== 1) throw new Error(`Container parameter matched ${matches.length} native parameters`)
        const before = matches[0]
        if (
          before.value === null ||
          !before.active ||
          (before.lower !== null && op.value < before.lower) ||
          (before.upper !== null && op.value > before.upper)
        ) {
          throw new Error(
            `Container parameter ${before.name} is inactive or outside native limits ` +
              `(active=${before.active}, value=${before.value}, limits=${before.lower}..${before.upper}, requested=${op.value})`,
          )
        }
        await call('liveParmSetUpdate', before.id, '', op.value)
        await call('liveUpdate')
        const after = await model.getParm(before.id)
        if (after.container !== id || after.value === null || Math.abs(after.value - op.value) > 1e-9 * Math.max(1, Math.abs(op.value))) {
          throw new Error('Native container parameter readback mismatch')
        }
        state.checks.push({ id: before.id, name: before.name, value: op.value })
        readback.push({
          kind: op.kind,
          container_id: id,
          container_name: await model.api<string>('GetContainerName', 'S', id),
          parameters: [
            {
              parameter_ref: before.id,
              name: before.name,
              previous: before.value,
              actual: after.value,
              requested: op.value,
              container: id,
              groupName: before.groupName,
              group: before.group,
            },
          ],
        })
      } else if (op.kind === 'set_parameter') {
        let id: string
        if (!op.target) {
          if (!('parameter_ref' in op.parameter)) {
            throw new Error('A targetless set_parameter requires an exact parameter_ref')
          }
          id = await parameterOwner(op.parameter.parameter_ref)
        } else {
          id = targetId(op.target)
        }
        await applyParameterOperation(op, id, model, state, resolution, parameters)
      } else if (op.kind === 'rename_geometry') {
        const id = targetId(op.target)
        const previous = geometryNames.get(id)
        await call('liveSetGeomName', id, op.name)
        const renamed = (await call<Model>('model')).geoms.find((g) => g.id === id)
        if (!renamed || renamed.name !== op.name) throw new Error('OpenVSP did not rename the geometry')
        geometryNames.set(id, renamed.name)
        readback.push({
          kind: op.kind,
          geometry_id: id,
          name: op.name,
          details: { previous_name: previous },
        })
      } else {
        throw new Error(`Unsupported design operation: ${(op as { kind?: string }).kind ?? 'unknown'}`)
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error)
      if (
        op.kind !== 'set_parameter' ||
        !/exists in several groups|is defined per section|Conflicting section selector/.test(message)
      ) {
        throw error
      }
      resolutionErrors.push(`operations[${operationIndex}] ${message}`)
    }
  }
  if (resolutionErrors.length) throw new Error(resolutionErrors.join(' | '))
}
