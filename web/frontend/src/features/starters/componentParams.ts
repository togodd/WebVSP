import type { ComponentDefinition, ComponentParam } from './componentCatalog.generated'
import type { ComponentParamValue } from './componentManifestStore'

export type ComponentParamValues = Record<string, ComponentParamValue>
export type ComponentParamErrorKey =
  | 'starter.invalidNumber'
  | 'starter.belowMin'
  | 'starter.aboveMax'
  | 'starter.invalidOption'
  | 'starter.invalidBoolean'

export function defaultComponentParams(definition: ComponentDefinition): ComponentParamValues {
  return Object.fromEntries(definition.params.map((param) => [param.key, param.default]))
}

export function validateComponentParams(
  definition: ComponentDefinition,
  values: ComponentParamValues,
): { ok: true; params: ComponentParamValues } | { ok: false; errorKey: ComponentParamErrorKey; paramKey?: string } {
  const params: ComponentParamValues = {}
  for (const param of definition.params) {
    const value = values[param.key]
    if (param.type === 'number') {
      if (typeof value !== 'number' || !Number.isFinite(value)) {
        return { ok: false, errorKey: 'starter.invalidNumber', paramKey: param.key }
      }
      if (param.min !== undefined && value < param.min) {
        return { ok: false, errorKey: 'starter.belowMin', paramKey: param.key }
      }
      if (param.max !== undefined && value > param.max) {
        return { ok: false, errorKey: 'starter.aboveMax', paramKey: param.key }
      }
    } else if (param.type === 'select') {
      const allowed = param.options?.some((option) => option.value === value) ?? false
      if (!allowed) return { ok: false, errorKey: 'starter.invalidOption', paramKey: param.key }
    } else if (typeof value !== 'boolean') {
      return { ok: false, errorKey: 'starter.invalidBoolean', paramKey: param.key }
    }
    params[param.key] = value
  }
  return { ok: true, params }
}

export function paramSummary(param: ComponentParam, value: ComponentParamValue): string {
  if (param.type === 'boolean') return value ? 'ON' : 'OFF'
  if (param.type === 'select') {
    const option = param.options?.find((item) => item.value === value)
    return option ? String(option.value) : String(value)
  }
  const numeric = typeof value === 'number' ? value : Number(value)
  const formatted = Number.isFinite(numeric)
    ? numeric.toLocaleString(undefined, { maximumFractionDigits: 4 })
    : String(value)
  return param.unit ? `${formatted} ${param.unit}` : formatted
}
