import { agentGeometryInspectV1, pythonEngineCall, WasmEngineError } from '../api/wasmEngine'
import { measureNativeJob, type NativeJobMeasurement } from '../api/bridgeMeasurement'
import type { Geometry, ModelContext, ModelIdentity } from '../modeling/contracts'
import type { EngineParameter } from '../modeling/parameterService'
import type { BrowserRunTarget } from './workspaceBridge'
import { createModelQueries } from './isolated/model'
import { boundGeometrySummary, inspectGeometrySummary, readInspectionSets, type GeometrySummary } from './isolated/inspectionSummary'

export const GEOMETRY_INSPECT_V1_ROUTE = 'engineering_geometry_inspect_v1'

interface GeometryReadFields {
  geometry: Geometry
  semantic_summary?: GeometrySummary
  section_id: string | null
  sections?: { id: string; xsecs: (string | { id: string; shape?: number; index?: number; kind?: 'rootAirfoilStation' | 'wingSection' })[] }[]
  parameters?: EngineParameter[]
  dimensions?: { name: string; value: number | null; parameter_ref?: string; section_id?: string | null }[]
  missing: string[]
  ambiguous_parameter_names?: string[]
  unmatched_parameters?: string[]
  parameter_id_sample?: string[]
}

interface BrowserGeometryRead extends GeometryReadFields {
  identity: ModelIdentity
  context: ModelContext
}

const encoder = new TextEncoder()
const includeFields = new Set(['sections', 'parameters', 'dimensions', 'constraints'])
const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)
const isId = (value: unknown): value is string => typeof value === 'string' && value.trim().length > 0
const isIndex = (value: unknown): value is number => typeof value === 'number' && Number.isSafeInteger(value) && value >= 0
const isIdList = (value: unknown): value is string[] => Array.isArray(value) && value.every(isId)
const isEpoch = (value: unknown): value is string => typeof value === 'string' && /^(0|[1-9][0-9]{0,19})$/.test(value) &&
  (value.length < 20 || value <= '18446744073709551615')
const fail = (code: string, message: string) => ({ ok: false as const, code, message })
const invalidReply = () => fail('INVALID_HOST_RESPONSE', 'The native geometry read returned an invalid response.')
const nativeFail = (code: string, message: string) =>
  // Reserve compatibility signals for the dispatcher/transport boundaries, not native payloads.
  fail(code === 'UNSUPPORTED_BRIDGE' || code === 'BROWSER_TOOL_FAILED' ? 'ENGINE_ERROR' : code, message)

async function bindModel(projectId: string, sessionId: string, epoch: string) {
  // Match Python json.dumps(..., ensure_ascii=False), including its comma spaces.
  const key = `[${[projectId, sessionId, epoch].map(item => JSON.stringify(item)).join(', ')}]`
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', encoder.encode(key)))
  return `model_${Array.from(digest, value => value.toString(16).padStart(2, '0')).join('')}`
}

/** The WebSocket bridge has already verified the run target against this browser. */
export async function runGeometryInspectV1(target: BrowserRunTarget, args: Record<string, unknown>, measurement?: NativeJobMeasurement) {
  const { model_ref, geometry_id, section, section_id, include, parameter_names, parameter_refs, parameter_query } = args
  const requestedNames = parameter_names === undefined ? [] : parameter_names
  const refs = parameter_refs === undefined ? [] : parameter_refs
  if (!isId(model_ref) || !isId(geometry_id) || !Array.isArray(include) || !include.length ||
      !include.every(field => includeFields.has(field)) || !isIdList(requestedNames) || !isIdList(refs) ||
      (parameter_query !== undefined && typeof parameter_query !== 'string')) {
    return fail('INVALID_ARGUMENT', 'Invalid geometry inspection arguments.')
  }

  let selector = ['none', '', '']
  if (section !== undefined) {
    if (!isRecord(section) || !isIndex(section.surface_index) || !isIndex(section.section_index) || section_id !== undefined) {
      return fail('INVALID_ARGUMENT', 'Use either zero-based section coordinates or a section ID.')
    }
    selector = ['index', String(section.surface_index), String(section.section_index)]
  } else if (section_id !== undefined) {
    if (!isId(section_id)) return fail('INVALID_ARGUMENT', 'Invalid section ID.')
    selector = ['id', section_id, '']
  }
  const names = requestedNames.map(name => name.toLowerCase())
  const fields = [...selector, ...['sections', 'parameters', 'dimensions'].map(field => include.includes(field) ? '1' : '0'),
    typeof parameter_query === 'string' ? parameter_query.trim().toLowerCase() : '',
    String(names.length), ...names, String(refs.length), ...refs]
  const packet = `${fields.length};${fields.map(field => `${encoder.encode(field).length}:${field}`).join('')}`

  let reply: unknown
  try {
    reply = await agentGeometryInspectV1(geometry_id, packet, measurement)
  } catch (error) {
    // Only an old engine's precise unknown-request error can trigger the legacy route.
    if (error instanceof WasmEngineError && !error.code && error.message === 'unknown request: agentGeometryInspectV1') {
      return fail('UNSUPPORTED_BRIDGE', 'This OpenVSP engine does not support atomic geometry inspection.')
    }
    return nativeFail(error instanceof WasmEngineError ? error.code ?? 'ENGINE_ERROR' : 'ENGINE_ERROR',
      error instanceof Error ? error.message : 'The native geometry read failed.')
  }

  if (!isRecord(reply)) return invalidReply()
  const { modelEpoch } = reply
  if (modelEpoch !== undefined) {
    if (!isEpoch(modelEpoch)) return invalidReply()
    // Compare the epoch observed by this exact native read, not a separate discovery job.
    // Stale scope takes precedence over a not-found result from a replacement model.
    if (model_ref !== await bindModel(target.project_id, target.session_id, modelEpoch)) {
      return fail('STALE_MODEL', 'The reference is not for this project’s current browser model.')
    }
  }
  if (reply.ok === false) {
    if (!isId(reply.code) || typeof reply.message !== 'string') return invalidReply()
    return nativeFail(reply.code, reply.message)
  }
  if ((reply.ok !== undefined && reply.ok !== true) || modelEpoch === undefined ||
      !isIndex(reply.engineRevision) || typeof reply.engineVersion !== 'string' ||
      !isRecord(reply.geometry) || reply.geometry.id !== geometry_id || !isIdList(reply.missing) ||
      (section_id !== undefined ? reply.section_id !== section_id : section !== undefined ? !isId(reply.section_id) : reply.section_id !== null)) {
    return invalidReply()
  }

  const { geometry, sections, parameters, dimensions, missing, ambiguous_parameter_names, unmatched_parameters, parameter_id_sample } =
    reply as unknown as GeometryReadFields
  const result: BrowserGeometryRead = {
    identity: { sessionId: target.session_id, modelEpoch },
    context: { sessionId: target.session_id, engineRevision: reply.engineRevision, engineVersion: reply.engineVersion },
    geometry, section_id: reply.section_id as string | null, sections, parameters, dimensions,
    missing: include.includes('constraints') && !missing.includes('driver_constraints') ? [...missing, 'driver_constraints'] : missing,
    ambiguous_parameter_names, unmatched_parameters, parameter_id_sample,
  }
  if (!names.length && !refs.length && /^(Wing|Fuselage|Prop)$/i.test(geometry.type)) {
    try {
      const model = createModelQueries(<T>(op: string, a?: string, b?: string, value?: number) =>
        measureNativeJob(measurement, () => pythonEngineCall(op, a, b, value) as Promise<T>))
      const [{ summary }, sets] = await Promise.all([
        inspectGeometrySummary(model, geometry), readInspectionSets(model, [geometry.id], true),
      ])
      // The deployed engine exposes these read-only API calls separately. Verify that
      // they all sampled the original model, including its revision, before publishing.
      const checkFields = ['none', '', '', '0', '0', '0', '', '0', '0']
      const checkPacket = `${checkFields.length};${checkFields.map(field => `${field.length}:${field}`).join('')}`
      const check = await agentGeometryInspectV1(geometry_id, checkPacket, measurement)
      if (isRecord(check) && check.modelEpoch !== modelEpoch) {
        return fail('STALE_MODEL', 'The model changed during the semantic geometry read.')
      }
      if (!isRecord(check) || check.ok === false || check.engineRevision !== reply.engineRevision) {
        result.missing = [...result.missing, 'semantic_summary_revision_changed']
      } else {
        summary.sets = sets.filter(set => set.geometry_ids.includes(geometry.id)).map(set => set.name)
        result.semantic_summary = boundGeometrySummary(summary)
      }
    } catch {
      result.missing = [...result.missing, 'semantic_summary']
    }
  }
  return result
}
