import { applyAgentDesignSnapshot, captureAgentDesignSnapshot, wasmRequest, WasmEngineError } from '../api/wasmEngine'
import { createBrowserModelingService, ModelingError, type ModelIdentity } from '../modeling'
import { startIsolatedAnalysis } from './analysisBridge'
import type { DesignInspection, DesignOperation, IsolatedSweepConditions, SweepSettings } from './isolatedSweep'
import type { BrowserRunTarget } from './workspaceBridge'

const MAX_BYTES = 3 * 1024 * 1024
const MAX_OPERATIONS = 128 // Keep in sync with design_tools.py.
const BASIC_TYPES = new Set(['wing', 'fuselage', 'pod', 'stack', 'ellipsoid', 'blank', 'bor', 'prop'])
const fail = (code: string, message: string, effect_state: 'no_change' | 'unknown' = 'no_change') => ({
  ok: false, code, message, effect_state,
})

/** Once a candidate has been promoted to the live model, later versions follow it. */
let autoFollowed = false

type CachedParameter = { id: string; name: string; groupName: string; group: string; container: string
  active: boolean; lower: number | null; upper: number | null; value: number | null; type: number }

/** Full parameter catalogues already read in this tab, keyed by candidate+geometry+station. */
const catalogueCache = new Map<string, CachedParameter[]>()
const CACHE_LIMIT = 24

function selectFromCatalogue(catalogue: CachedParameter[], query: DesignInspection) {
  let rows = catalogue
  if (query.parameter_names?.length) {
    const wanted = query.parameter_names.map(name => name.trim().toLowerCase())
    const byName = new Map(rows.map(item => [item.name.toLowerCase(), item]))
    return {
      snapshot_sha256: '', geometries: undefined, geometry: undefined, surfaces: undefined,
      section_id: undefined, parameters: wanted.map(name => byName.get(name)).filter(Boolean).slice(query.offset, query.offset + query.limit),
      analysis_settings: undefined, total: wanted.filter(name => byName.has(name)).length, next_offset: null,
      from_catalogue: true,
    }
  }
  if (query.parameter_query) {
    const term = query.parameter_query.trim().toLowerCase()
    rows = rows.filter(item => `${item.name} ${item.group} ${item.groupName}`.toLowerCase().includes(term))
  }
  const pageRows = rows.slice(query.offset, query.offset + query.limit)
  return {
    snapshot_sha256: '', geometries: undefined, geometry: undefined, surfaces: undefined,
    section_id: undefined, parameters: pageRows, analysis_settings: undefined,
    total: rows.length, next_offset: query.offset + query.limit < rows.length ? query.offset + query.limit : null,
    from_catalogue: true,
  }
}

async function sha256(bytes: Uint8Array<ArrayBuffer>) {
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))
  return Array.from(digest, byte => byte.toString(16).padStart(2, '0')).join('')
}

async function encode(bytes: Uint8Array<ArrayBuffer>) {
  if (!bytes.byteLength || bytes.byteLength > MAX_BYTES) throw new Error('Snapshot is empty or exceeds the 3 MiB Agent transport limit')
  // Do not use Function.apply on a multi-megabyte typed array.
  let binary = ''
  for (let index = 0; index < bytes.length; index += 8192) {
    binary += String.fromCharCode(...bytes.subarray(index, index + 8192))
  }
  return { snapshot_base64: btoa(binary), snapshot_sha256: await sha256(bytes) }
}

async function decode(args: Record<string, unknown>) {
  const { snapshot_base64, snapshot_sha256 } = args
  if (typeof snapshot_base64 !== 'string' || !snapshot_base64 || snapshot_base64.length > 4 * Math.ceil(MAX_BYTES / 3) ||
      typeof snapshot_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(snapshot_sha256)) throw new Error('Invalid native snapshot')
  const bytes = Uint8Array.from(atob(snapshot_base64), char => char.charCodeAt(0))
  if (!bytes.byteLength || bytes.byteLength > MAX_BYTES || await sha256(bytes) !== snapshot_sha256) throw new Error('Snapshot failed integrity verification')
  return bytes
}

/** These routes are called only by the browser bridge after it checks the run target. */
export async function runAgentDesign(api: string, target: BrowserRunTarget, args: Record<string, unknown>) {
  if (api === 'engineering_design_snapshot') {
    const service = createBrowserModelingService()
    try {
      const before = await service.model.getInfo()
      if (before.identity.sessionId !== target.session_id) return fail('STALE_MODEL', 'The browser identity changed.')
      if (before.geometries.some(geom => /^(?:ngon|ngonmesh)$/i.test(geom.type))) {
        // NGonMeshGeom::EncodeXml does not store the mesh: don't present this
        // lossy round trip as a faithful candidate base or overwrite it on apply.
        return fail('UNSUPPORTED_GEOMETRY', 'A native NGon mesh cannot round-trip through .vsp3. Remove it yourself or use a model without it.')
      }
      const geometry_types = (await service.geometry.listTypes(before.identity)).filter(type => BASIC_TYPES.has(type.toLowerCase()))
      const snapshot = await captureAgentDesignSnapshot()
      const after = await service.model.getInfo(before.identity)
      if (before.context.engineRevision !== after.context.engineRevision || before.fileName !== after.fileName) {
        return fail('STALE_BASE', 'The current model changed during capture.')
      }
      return { identity: before.identity, context: after.context, model_name: after.fileName,
        geometry_count: after.geometries.length, geometry_types, ...await encode(snapshot.bytes) }
    } finally { service.close() }
  }
  if (api === 'engineering_design_blank_base') {
    try {
      const { captureBlankDesignBase } = await import('./isolatedSweep')
      const blank = await captureBlankDesignBase()
      if (blank.geometry_count !== 0) throw new Error('A new isolated model unexpectedly contains geometry')
      return { geometry_count: 0, geometry_types: blank.geometry_types, ...await encode(blank.bytes) }
    } catch (error) {
      return fail('BLANK_BASE_FAILED', error instanceof Error ? error.message : 'The isolated engine could not create a new model.')
    }
  }
  if (api === 'engineering_design_candidate_create' || api === 'engineering_design_candidate_analyze' ||
      api === 'engineering_design_candidate_inspect' || api === 'engineering_design_candidate_preview') {
    try {
      const bytes = await decode(args)
      const name = typeof args.model_name === 'string' ? args.model_name : ''
      if (api === 'engineering_design_candidate_create') {
        if (!Array.isArray(args.operations) || args.operations.length < 1 || args.operations.length > MAX_OPERATIONS) {
          return fail('INVALID_ARGUMENT', `One to ${MAX_OPERATIONS} typed operations are required.`)
        }
        // Everything the worker measured travels with the receipt: dropping a field here
    // silently hides warnings and the measured planform from the caller.
    const buildExtras = (result: { already_at_value?: string[]; warnings?: string[]
      planform?: unknown[]; changed_after_write?: unknown[]; changed_after_write_airfoil?: unknown[] }) => ({
      ...(result.already_at_value ? { already_at_value: result.already_at_value } : {}),
      ...(result.warnings ? { warnings: result.warnings } : {}),
      ...(result.planform ? { planform: result.planform } : {}),
      ...(result.changed_after_write ? { changed_after_write: result.changed_after_write } : {}),
      ...(result.changed_after_write_airfoil ? { changed_after_write_airfoil: result.changed_after_write_airfoil } : {}),
    })
    const { buildIsolatedDesign } = await import('./isolatedSweep')
        // Ask for the native tessellation in the same worker run so the viewport can
        // show every candidate as it is built, without a second job.
        const result = await buildIsolatedDesign({ bytes, name }, args.operations as DesignOperation[], { display: true })
        const snapshot = await encode(result.bytes)
        if (snapshot.snapshot_sha256 !== result.snapshotSha256) throw new Error('Candidate bytes failed integrity verification')
        if (result.meshes?.length) {
          const { useCandidateView } = await import('./candidateView')
          useCandidateView.getState().show({
            label: typeof args.label === 'string' && args.label ? args.label : name || 'candidate',
            digest: result.snapshotSha256,
            meshes: result.meshes,
            snapshot: { snapshot_sha256: result.snapshotSha256, snapshot_base64: snapshot.snapshot_base64 },
          })
        }
        // A candidate built from a blank base has nothing to overwrite, so it becomes the
        // live model straight away; later edits follow it in, replacing the previous
        // version instead of stacking a translucent overlay on top of it.
        const fromBlank = args.model_ref === 'blank'
        if (fromBlank || autoFollowed) {
          const opened = await openCandidateAsModel()
          autoFollowed = opened.ok
          if (opened.ok) {
            const { useCandidateView } = await import('./candidateView')
            useCandidateView.getState().clear()
          }
          return { ...snapshot, ...buildExtras(result), readback: result.readback, geometry_count: result.geometryCount,
            ...(opened.ok ? { live_path: opened.path, live_model: true } : { live_model: false, live_error: opened.message }) }
        }
        return { ...snapshot, ...buildExtras(result), readback: result.readback, geometry_count: result.geometryCount }
      }
      if (api === 'engineering_design_candidate_inspect') {
        const query = args.query as DesignInspection
        // A full catalogue read already happened for this geometry? Answer name and
        // substring probes from it instead of paying another worker round-trip. This is
        // what stops a model from "discovering" a geometry one parameter at a time.
        const key = `${args.snapshot_sha256}:${query.geometry_id ?? ''}:${query.section ? `${query.section.surface_index}/${query.section.section_index}` : ''}`
        const cached = catalogueCache.get(key)
        const filtered = cached ? selectFromCatalogue(cached, query) : null
        if (filtered) return filtered
        const { inspectIsolatedDesign } = await import('./isolatedSweep')
        const reply = await inspectIsolatedDesign({ bytes, name }, query)
        if (!query.geometry_id && !query.parameter_query && !query.parameter_names && reply.geometries === undefined) {
          return reply
        }
        if (query.geometry_id && !query.parameter_query && !query.parameter_names && query.offset === 0
            && (reply.total ?? 0) <= (query.limit ?? 0) && reply.parameters?.length) {
          if (catalogueCache.size >= CACHE_LIMIT) {
            const oldest = catalogueCache.keys().next().value
            if (oldest) catalogueCache.delete(oldest)
          }
          catalogueCache.set(key, reply.parameters.map(item => ({ ...item })))
        }
        return reply
      }
      if (api === 'engineering_design_candidate_preview') {
        const [{ previewIsolatedDesign }, { showCandidatePreview }] = await Promise.all([
          import('./isolatedSweep'), import('./designPreview'),
        ])
        const preview = await previewIsolatedDesign({ bytes, name })
        if (preview.snapshotSha256 !== args.snapshot_sha256) throw new Error('Preview did not match the requested candidate')
        const displayed = showCandidatePreview(preview.meshes, name, preview.snapshotSha256)
        return { shown: true, snapshot_sha256: preview.snapshotSha256, ...displayed }
      }
      return await startIsolatedAnalysis(target, async () => ({ bytes, name }),
        args.conditions as IsolatedSweepConditions, args.analysis_settings as SweepSettings | undefined)
    } catch (error) {
      return fail(api === 'engineering_design_candidate_create' ? 'BUILD_FAILED' :
        api === 'engineering_design_candidate_inspect' ? 'INSPECTION_FAILED' :
        api === 'engineering_design_candidate_preview' ? 'PREVIEW_FAILED' : 'ANALYSIS_START_FAILED',
        error instanceof Error
          ? `${error.message}${error.stack ? ` | ${error.stack.split('\n').slice(0, 3).join(' <- ')}` : ''}`
          : 'The isolated worker could not complete its request.')
    }
  }
  // Forward design starts from an empty vehicle, so promoting it must create the
  // new model rather than edit whatever the tab currently holds.
  if (api === 'engineering_design_candidate_apply_new_model') {
    const service = createBrowserModelingService()
    let cleared = false
    try {
      const candidate = await decode(args)
      const modelName = typeof args.model_name === 'string' ? args.model_name : ''
      // An explicit new model discards the tab's unsaved state; the tool is approval-gated.
      await wasmRequest('POST', '/file/new')
      cleared = true
      const blank = await captureAgentDesignSnapshot()
      const blankBytes = new Uint8Array(blank.bytes)
      const info = await service.model.getInfo()
      await applyAgentDesignSnapshot(blankBytes, candidate, info.identity.modelEpoch, info.context.engineRevision)
      const after = await service.model.getInfo()
      if (after.identity.sessionId !== info.identity.sessionId || after.identity.modelEpoch === info.identity.modelEpoch
          || after.context.engineRevision <= info.context.engineRevision) {
        return fail('OUTCOME_UNKNOWN', 'The new model did not return a verified replacement identity.', 'unknown')
      }
      const { useCandidateView } = await import('./candidateView')
      useCandidateView.getState().clear()
      return { identity: after.identity, context: after.context, geometry_count: after.geometries.length,
        model_name: modelName, replaced_live_model: true }
    } catch (error) {
      if (error instanceof WasmEngineError && error.outcome === 'not_written') {
        return fail(error.code ?? 'APPLY_UNAVAILABLE', error.message)
      }
      if (!cleared) return fail('INVALID_ARGUMENT', error instanceof Error ? error.message : 'Candidate validation failed.')
      return fail('OUTCOME_UNKNOWN', 'The new model could not be confirmed; inspect the model before continuing.', 'unknown')
    } finally { service.close() }
  }
  if (api !== 'engineering_design_candidate_apply') return fail('INVALID_ARGUMENT', 'Unknown design operation.')

  const identity = args.identity as ModelIdentity | undefined
  const revision = args.base_revision
  if (!identity || identity.sessionId !== target.session_id || typeof identity.modelEpoch !== 'string' ||
      typeof revision !== 'number' || !Number.isSafeInteger(revision) || revision < 0 || !args.base || typeof args.base !== 'object') {
    return fail('INVALID_ARGUMENT', 'A bound model identity, revision and base snapshot are required.')
  }
  const service = createBrowserModelingService()
  let dispatched = false
  try {
    const [base, candidate] = await Promise.all([decode(args.base as Record<string, unknown>), decode(args)])
    const before = await service.model.getInfo(identity)
    if (before.context.engineRevision !== revision) return fail('STALE_BASE', 'The current model has changed since this candidate was built.')
    dispatched = true
    await applyAgentDesignSnapshot(base, candidate, identity.modelEpoch, revision)
    const after = await service.model.getInfo()
    if (after.identity.sessionId !== identity.sessionId || after.identity.modelEpoch === identity.modelEpoch || after.context.engineRevision <= revision) {
      return fail('OUTCOME_UNKNOWN', 'The live model did not return a verified replacement identity.', 'unknown')
    }
    const { useCandidateView } = await import('./candidateView')
    useCandidateView.getState().clear()
    return { identity: after.identity, context: after.context, geometry_count: after.geometries.length }
  } catch (error) {
    if (error instanceof WasmEngineError && error.outcome === 'not_written') {
      const code = error.code ?? 'APPLY_UNAVAILABLE'
      return fail(code, error.message)
    }
    if (!dispatched) return fail(error instanceof ModelingError ? error.code : 'INVALID_ARGUMENT',
      error instanceof Error ? error.message : 'Candidate validation failed.')
    return fail('OUTCOME_UNKNOWN', 'The live write could not be confirmed; inspect the model before doing anything else.', 'unknown')
  } finally { service.close() }
}


/**
 * Open the candidate the Agent is showing as a real, editable model in the tab.
 *
 * It is written into the workspace and opened through the same path as Files > Open, so
 * OpenVSP's own screens, the geometry tree and picking all work. The file exists, so the
 * user can keep editing and save with Ctrl+S; nothing overwrites an existing file.
 */
export async function openCandidateAsModel(): Promise<{ ok: boolean; path?: string; message?: string; code?: string }> {
  const { useCandidateView } = await import('./candidateView')
  const state = useCandidateView.getState()
  if (!state.snapshot || !state.label) return { ok: false, message: 'No candidate is being shown.' }
  const { engineWriteFile, readEngineFile } = await import('../api/wasmEngine')
  const { openWorkspaceModel } = await import('../api/openWorkspaceModel')
  const { WORKSPACE_ROOT } = await import('../api/workspacePersistence')
  const bytes = Uint8Array.from(atob(state.snapshot.snapshot_base64), char => char.charCodeAt(0))
  const base = (state.label || 'candidate').replace(/[^A-Za-z0-9._-]+/g, '_').slice(0, 60) || 'candidate'
  for (let index = 0; index < 50; index += 1) {
    const path = `${WORKSPACE_ROOT}/${index ? `${base}-${index + 1}` : base}.vsp3`
    const exists = await readEngineFile(path).then(() => true).catch(() => false)
    if (exists) continue
    try {
      await engineWriteFile(path, bytes)
      await openWorkspaceModel(path)
      useCandidateView.getState().markOpened(path)
      return { ok: true, path }
    } catch (error) {
      return { ok: false, message: error instanceof Error ? error.message : String(error) }
    }
  }
  return { ok: false, message: 'Could not find a free file name.' }
}

/** Save the live model back to the file the candidate was opened from. */
export async function saveCandidateModel(path: string): Promise<{ ok: boolean; path?: string; message?: string }> {
  const { saveWorkspaceModel } = await import('../api/wasmEngine')
  try {
    await saveWorkspaceModel(path)
    return { ok: true, path }
  } catch (error) {
    return { ok: false, message: error instanceof Error ? error.message : String(error) }
  }
}
