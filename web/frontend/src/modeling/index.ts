import { api } from '../api/client'
import type { ModelTree } from '../api/types'
import type { NativeJobMeasurement } from '../api/bridgeMeasurement'
import { callGuarded, discoverModel, discoverModelingProtocol, getEngineSessionId, WasmEngineError } from '../api/wasmEngine'
import { ModelingError, type ModelIdentity } from './contracts'
import { createReadService, raceClose } from './readService'
import { parseModelingProtocol } from './protocol'
import { protocolCapabilities } from './protocolCapabilities'
export type { ModelingProtocolOperation, ModelingProtocolResult } from './protocol'
export type { ProtocolCapability, ProtocolCapabilityStatus } from './protocolCapabilities'
import { createParameterService } from './parameterService'
import type { CrossSectionShapeSurface, CrossSectionSurface, EngineParameter, ParameterReadAdapter } from './parameterService'
import { createWriteService, type CreateGeometryInput, type MoveGeometryInput } from './writeService'
import { createParameterWriteService, type ParameterWriteInput } from './parameterWriteService'
import { createWingService } from './wingService'
import { createFuselageService } from './fuselageService'

export * from './contracts'
export type { ModelingReadAdapter } from './readService'
export { createParameterService } from './parameterService'
export type { ParameterOwner, ParameterWriteAdapter, ParameterWriteInput } from './parameterWriteService'
export type { CrossSectionShapeSurface, CrossSectionSurface, EngineParameter, ParameterReadAdapter } from './parameterService'

/** Identity guarding detects replacement at each engine job, not concurrent edits or reentrancy. */
export function createBrowserModelingService(measurement?: NativeJobMeasurement) {
  const sessionId = getEngineSessionId()
  const controller = new AbortController()
  const measurementArgs: [NativeJobMeasurement] | [] = measurement ? [measurement] : []
  const presentModel = (tree: ModelTree) => {
    const name = tree.fileName
    return { ...tree, fileName: name === 'Unnamed.vsp3' ? '' : name.startsWith('/home/web_user/') ? name.slice('/home/web_user/'.length) : name.replace(/^\//, '') }
  }
  const read = createReadService({
    model: async () => presentModel(await discoverModel<ModelTree>(controller.signal, ...measurementArgs)), bbox: api.bbox,
  }, sessionId)
  function identity(value: ModelIdentity): ModelIdentity {
    if (controller.signal.aborted) throw new ModelingError('SESSION_CLOSED', 'Modeling session is closed')
    if (!value) throw new ModelingError('INVALID_ARGUMENT', 'A valid model identity is required')
    let tokenSessionId: unknown, modelEpoch: unknown
    try {
      tokenSessionId = value.sessionId
      if (controller.signal.aborted) throw new ModelingError('SESSION_CLOSED', 'Modeling session is closed')
      modelEpoch = value.modelEpoch
    } catch {
      if (controller.signal.aborted) throw new ModelingError('SESSION_CLOSED', 'Modeling session is closed')
      throw new ModelingError('INVALID_ARGUMENT', 'A valid model identity is required')
    }
    if (controller.signal.aborted) throw new ModelingError('SESSION_CLOSED', 'Modeling session is closed')
    if (typeof tokenSessionId !== 'string' || !tokenSessionId.trim() || typeof modelEpoch !== 'string' || !/^(0|[1-9][0-9]*)$/.test(modelEpoch) || modelEpoch.length > 20 || (modelEpoch.length === 20 && modelEpoch > '18446744073709551615')) throw new ModelingError('INVALID_ARGUMENT', 'A valid model identity is required')
    if (tokenSessionId !== sessionId) throw new ModelingError('STALE_MODEL', 'Model identity does not match this session')
    return Object.freeze({ sessionId: tokenSessionId, modelEpoch })
  }
  function scoped(token: ModelIdentity) {
    const call = <T>(op: Parameters<typeof callGuarded>[0], a = '', b = '', value = 0) =>
      callGuarded<T>(op, a, b, value, token.modelEpoch, controller.signal, ...measurementArgs)
    const model = async () => {
      const tree = await call<ModelTree>('model')
      return presentModel(tree)
    }
    const readScoped = createReadService({
      model: async () => {
        try { return await model() } catch (error) {
          if (error instanceof WasmEngineError && error.code === 'STALE_MODEL') throw new ModelingError('STALE_MODEL', 'The model identity is stale')
          throw error
        }
      },
      geomTypes: async () => {
        try { return await call<string[]>('geomTypes') } catch (error) {
          if (error instanceof WasmEngineError && error.code === 'STALE_MODEL') throw new ModelingError('STALE_MODEL', 'The model identity is stale')
          throw error
        }
      },
      bbox: async () => {
        try { return await call<Awaited<ReturnType<typeof api.bbox>>>('bbox') } catch (error) {
          if (error instanceof WasmEngineError && error.code === 'STALE_MODEL') throw new ModelingError('STALE_MODEL', 'The model identity is stale')
          throw error
        }
      },
    }, sessionId)
    // Also close scoped reads when the parent handle closes.
    const abort = () => readScoped.close()
    controller.signal.addEventListener('abort', abort, { once: true })
    const dispose = () => { controller.signal.removeEventListener('abort', abort); readScoped.close() }
    const adapter: ParameterReadAdapter = {
      surfaces: (id) => call<CrossSectionSurface[]>('geomXSecs', id),
      fuselageShapes: (id) => call<CrossSectionShapeSurface[]>('fuselageXSecShapes', id),
      wingShapes: (id) => call<CrossSectionShapeSurface[]>('wingXSecShapes', id),
      fuselageLength: (id) => call<EngineParameter>('fuselageLength', id),
      list: (owner, id) => call<string[]>(owner === 'geometry' ? 'geomParmIDs' : 'xsecParmIDs', id),
      get: (owner, id, parm) => call<EngineParameter>(owner === 'geometry' ? 'geomParm' : 'xsecParm', id, parm),
    }
    const parameter = createParameterService(adapter, controller.signal)
    const write = createWriteService({
      model: () => call<ModelTree>('model'),
      geomTypes: () => call<string[]>('geomTypes'),
      addGeom: (type, parent) => call<{ id: string }>('addGeom', type, parent ?? ''),
      geomOrigin: (id) => call<[number, number, number]>('origin', id),
      moveGeoms: (ids, delta) => call<{ ok: boolean }>('move', ids.join(','), delta.join(',')),
    }, controller.signal)
    const parameterWrite = createParameterWriteService({
      set: (owner, ownerId, parameterId, value) => call<{ actual: number }>(owner === 'geometry' ? 'geomSetParm' : 'xsecSetParm', ownerId, parameterId, value),
    }, controller.signal)
    const sets = async () => {
      const [count, tree, uiSets] = await Promise.all([
        call<number>('liveNumSets'),
        model(),
        call<{ revision?: number; sets?: Array<{ index: number; name: string; member_count: number }> }>('agentUiSets').catch(() => null),
      ])
      const names = await Promise.all(
        Array.from({ length: count }, (_, index) => call<string>('liveSetName', '', '', index)),
      )
      // agentUiSets scans all user sets (>=3) natively in C++ in a single tick (up to 16 non-empty sets).
      // When fewer than 16 entries are returned, any unlisted user set is guaranteed to have 0 members.
      const nonEmptyUserSets =
        uiSets && Array.isArray(uiSets.sets) && uiSets.sets.length < 16
          ? new Set(uiSets.sets.filter((s) => s.member_count > 0).map((s) => s.index))
          : null
      const result: Array<{ index: number; name: string; geometry_ids: string[] }> = []
      const queries: Array<{ setIdx: number; geomId: string }> = []
      for (let index = 0; index < count; index += 1) {
        result.push({ index, name: names[index] ?? '', geometry_ids: [] })
        if (index < 3 || nonEmptyUserSets === null || nonEmptyUserSets.has(index)) {
          for (const geom of tree.geoms) queries.push({ setIdx: index, geomId: geom.id })
        }
      }
      for (let i = 0; i < queries.length; i += 64) {
        const chunk = queries.slice(i, i + 64)
        const flags = await Promise.all(chunk.map((q) => call<boolean>('liveGetSetFlag', q.geomId, '', q.setIdx)))
        for (let j = 0; j < chunk.length; j += 1) {
          if (flags[j]) result[chunk[j].setIdx].geometry_ids.push(chunk[j].geomId)
        }
      }
      return result
    }
    return { read: readScoped, parameter, write, parameterWrite, sets, wing: createWingService({ geometry: readScoped.geometry, parameters: parameter }), fuselage: createFuselageService(readScoped.geometry, parameter), dispose }
  }
  async function run<T>(token: ModelIdentity, fn: (scope: ReturnType<typeof scoped>, token: ModelIdentity) => Promise<T>): Promise<T> {
    const t = identity(token), scope = scoped(t)
    try { return await fn(scope, t) } finally { scope.dispose() }
  }
  async function protocol() {
    const checkOpen = () => { if (controller.signal.aborted) throw new ModelingError('SESSION_CLOSED', 'Modeling session is closed') }
    checkOpen()
    try {
      const manifest = await raceClose(controller.signal, () => discoverModelingProtocol(controller.signal))
      checkOpen()
      const result = parseModelingProtocol(manifest, checkOpen)
      checkOpen()
      if (result.status !== 'valid') throw new Error('Invalid protocol manifest')
      return result
    } catch {
      checkOpen()
      throw new ModelingError('ENGINE_ERROR', 'The OpenVSP engine request failed')
    }
  }
  return {
    close() { controller.abort(); read.close() },
    protocol,
    async declaredCapabilities() {
      const declaration = await protocol()
      if (controller.signal.aborted) throw new ModelingError('SESSION_CLOSED', 'Modeling session is closed')
      return protocolCapabilities(declaration)
    },
    capabilities() {
      const result = read.capabilities()
      return { ...result, features: result.features.map((c) => ['parameter.read', 'wing.read', 'fuselage.read', 'parameter.write', 'geometry.create', 'geometry.move'].includes(c.name) ? { name: c.name, status: 'supported' as const } : c) }
    },
    model: {
      getInfo: (token?: ModelIdentity) => token === undefined ? read.model.getInfo() : run(token, (s, t) => s.read.model.getInfo(t)),
      getSelection: (token: ModelIdentity) => run(token, (s) => s.read.model.getSelection()),
      getVisibleSurfaceBounds: (token: ModelIdentity) => run(token, (s) => s.read.model.getVisibleSurfaceBounds()),
    },
    sets: (token: ModelIdentity) => run(token, (s) => s.sets()),
    geometry: {
      listTypes: (token: ModelIdentity) => run(token, (s) => s.read.geometry.listTypes()),
      list: (token: ModelIdentity) => run(token, (s) => s.read.geometry.list()),
      get: (id: string, token: ModelIdentity) => run(token, (s, t) => s.read.geometry.get(id, t)),
    },
    parameter: {
      listSurfaces: (id: string, token: ModelIdentity) => run(token, (s, t) => s.parameter.listSurfaces(id, t)),
      getFuselageLength: (id: string, token: ModelIdentity) => run(token, (s, t) => s.parameter.getFuselageLength(id, t)),
      listGeometryParameterIds: (id: string, token: ModelIdentity) => run(token, (s, t) => s.parameter.listGeometryParameterIds(id, t)),
      listCrossSectionParameterIds: (id: string, token: ModelIdentity) => run(token, (s, t) => s.parameter.listCrossSectionParameterIds(id, t)),
      getGeometryParameter: (id: string, parm: string, token: ModelIdentity) => run(token, (s, t) => s.parameter.getGeometryParameter(id, parm, t)),
      getCrossSectionParameter: (id: string, parm: string, token: ModelIdentity) => run(token, (s, t) => s.parameter.getCrossSectionParameter(id, parm, t)),
      set: (input: ParameterWriteInput, token: ModelIdentity) => run(token, (s, t) => s.parameterWrite.set(input, t)),
    },
    write: {
      create: (input: CreateGeometryInput, token: ModelIdentity) => run(token, (s, t) => s.write.create(input, t)),
      move: (input: MoveGeometryInput, token: ModelIdentity) => run(token, (s, t) => s.write.move(input, t)),
    },
    wing: {
      get: (id: string, token: ModelIdentity) => run(token, (s, t) => s.wing.get(id, t)),
      getSectionDimensions: (id: string, sectionId: string, token: ModelIdentity) => run(token, (s, t) => s.wing.getSectionDimensions(id, sectionId, t)),
    },
    fuselage: { get: (id: string, token: ModelIdentity) => run(token, (s, t) => s.fuselage.get(id, t)) },
  }
}
