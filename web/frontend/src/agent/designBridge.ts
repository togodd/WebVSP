import { applyAgentDesignSnapshot, captureAgentDesignSnapshot, wasmRequest, WasmEngineError } from '../api/wasmEngine'
import { createBrowserModelingService, ModelingError, type ModelIdentity } from '../modeling'
import { runAgentAnalysis, startIsolatedAnalysis } from './analysisBridge'
import type { CompMassOptions, DesignInspection, DesignOperation, IsolatedSweepConditions, SweepSettings } from './isolatedSweep'
import type { BrowserRunTarget } from './workspaceBridge'
import { agentBase } from './api'
import { candidateSnapshots, SnapshotCacheMiss } from './snapshotStore'

const MAX_BYTES = 32 * 1024 * 1024
// Small snapshots stay inline; larger ones are fetched in bounded chunks from
// the page's content-addressed cache.
const INLINE_BYTES = 3 * 1024 * 1024
const SNAPSHOT_CHUNK_BYTES = 1024 * 1024
const MAX_OPERATIONS = 128 // Keep in sync with design_tools.py.
const fail = (code: string, message: string, effect_state: 'no_change' | 'unknown' = 'no_change') => ({
  ok: false, code, message, effect_state,
})

async function sha256(bytes: Uint8Array<ArrayBuffer>) {
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))
  return Array.from(digest, byte => byte.toString(16).padStart(2, '0')).join('')
}

async function encode(bytes: Uint8Array<ArrayBuffer>) {
  if (!bytes.byteLength || bytes.byteLength > MAX_BYTES) throw new Error('Snapshot is empty or exceeds the 32 MiB Agent transport limit')
  const snapshot_sha256 = await candidateSnapshots.put(bytes)
  if (bytes.byteLength > INLINE_BYTES) return { snapshot_sha256, snapshot_size: bytes.byteLength, snapshot_cache_protocol: 2 }
  // Do not use Function.apply on a multi-megabyte typed array.
  let binary = ''
  for (let index = 0; index < bytes.length; index += 8192) {
    binary += String.fromCharCode(...bytes.subarray(index, index + 8192))
  }
  return { snapshot_base64: btoa(binary), snapshot_sha256, snapshot_size: bytes.byteLength, snapshot_cache_protocol: 1 }
}

async function decode(args: Record<string, unknown>, target: BrowserRunTarget) {
  const { snapshot_base64, snapshot_sha256 } = args
  if (typeof snapshot_sha256 === 'string' && /^[a-f0-9]{64}$/.test(snapshot_sha256) && snapshot_base64 === undefined) {
    try { return candidateSnapshots.get(snapshot_sha256) }
    catch (error) { if (!(error instanceof SnapshotCacheMiss) || typeof args.snapshot_artifact !== 'string') throw error }
    const path = `/api/projects/${encodeURIComponent(target.project_id)}/artifacts/${encodeURIComponent(args.snapshot_artifact as string)}/raw`
    const response = await fetch(`${agentBase()}${path}`, { cache: 'no-store', redirect: 'error' })
    if (!response.ok || !response.body) throw new Error('Frozen snapshot artifact unavailable')
    const reader = response.body.getReader()
    const chunks: Uint8Array[] = []
    let size = 0
    try {
      while (true) {
        const { value, done } = await reader.read()
        if (done) break
        size += value.byteLength
        if (size > MAX_BYTES) throw new Error('Snapshot exceeds 32 MiB')
        chunks.push(value)
      }
    } finally { await reader.cancel() }
    const bytes = new Uint8Array(size)
    let offset = 0
    for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength }
    await candidateSnapshots.put(bytes, snapshot_sha256)
    return bytes
  }
  if (typeof snapshot_base64 !== 'string' || !snapshot_base64 || snapshot_base64.length > 4 * Math.ceil(MAX_BYTES / 3) ||
      typeof snapshot_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(snapshot_sha256)) throw new Error('Invalid native snapshot')
  const bytes = Uint8Array.from(atob(snapshot_base64), char => char.charCodeAt(0))
  if (!bytes.byteLength || bytes.byteLength > MAX_BYTES || await sha256(bytes) !== snapshot_sha256) throw new Error('Snapshot failed integrity verification')
  await candidateSnapshots.put(bytes, snapshot_sha256)
  return bytes
}

/** These routes are called only by the browser bridge after it checks the run target. */
export async function runAgentDesign(api: string, target: BrowserRunTarget, args: Record<string, unknown>, signal?: AbortSignal,
  onProgress?: (progress: import('./isolated/types').NativeProgress) => void) {
  if (api === 'engineering_design_solver_build') return runAgentAnalysis('engineering_analysis_build', target, {})
  if (api === 'engineering_design_snapshot_read') {
    const digest = args.snapshot_sha256, offset = args.offset, length = args.length
    if (typeof digest !== 'string' || !/^[a-f0-9]{64}$/.test(digest) ||
        typeof offset !== 'number' || !Number.isSafeInteger(offset) || offset < 0 ||
        typeof length !== 'number' || !Number.isSafeInteger(length) || length < 1 || length > SNAPSHOT_CHUNK_BYTES) {
      return fail('INVALID_ARGUMENT', 'A digest, non-negative offset and bounded chunk length are required.')
    }
    try {
      const { bytes: chunk, size } = candidateSnapshots.readChunk(digest, offset, length)
      const end = offset + chunk.byteLength
      let binary = ''
      for (let index = 0; index < chunk.length; index += 8192) {
        binary += String.fromCharCode(...chunk.subarray(index, index + 8192))
      }
      return { data_base64: btoa(binary), eof: end >= size, size }
    } catch (error) {
      if (error instanceof SnapshotCacheMiss) return fail('SNAPSHOT_MISS', 'Snapshot handle expired; resend the frozen bytes.')
      throw error
    }
  }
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
      const geometry_types = await service.geometry.listTypes(before.identity)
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
      const blank = await captureBlankDesignBase({ signal })
      if (blank.geometry_count !== 0) throw new Error('A new isolated model unexpectedly contains geometry')
      return { geometry_count: 0, geometry_types: blank.geometry_types, ...await encode(blank.bytes) }
    } catch (error) {
      return fail('BLANK_BASE_FAILED', error instanceof Error ? error.message : 'The isolated engine could not create a new model.')
    }
  }
  if (api === 'engineering_design_candidate_create' || api === 'engineering_design_candidate_analyze' ||
      api === 'engineering_design_candidate_inspect' || api === 'engineering_design_candidate_preview' || api === 'engineering_design_comp_mass' || api === 'engineering_design_python' || api === 'engineering_design_study' || api === 'engineering_design_native_analysis' || api === 'engineering_design_render_views') {
    try {
      const bytes = await decode(args, target)
      const name = typeof args.model_name === 'string' ? args.model_name : ''
      if (api === 'engineering_design_render_views') {
        const { renderIsolatedViews } = await import('./isolatedSweep')
        const { bytes: png, ...view } = await renderIsolatedViews({ bytes, name }, args.annotations as import('../viewport/renderEngineeringViews').ViewAnnotations, { signal })
        const encoded = await encode(png)
        return { ...view, image: { name: 'engineering-views.png',
          snapshot_sha256: encoded.snapshot_sha256, snapshot_base64: encoded.snapshot_base64, snapshot_size: encoded.snapshot_size } }
      }
      if (api === 'engineering_design_native_analysis') {
        const { runIsolatedNativeAnalysis } = await import('./isolatedSweep')
        const result = await runIsolatedNativeAnalysis({ bytes, name }, args.options as import('./isolated/types').NativeAnalysisOptions, { signal, onProgress })
        return { ...result, products: await Promise.all(result.products.map(async product => {
          const encoded = await encode(product.bytes)
          return { name: product.name, snapshot_sha256: encoded.snapshot_sha256,
            snapshot_size: encoded.snapshot_size, snapshot_base64: encoded.snapshot_base64 }
        })) }
      }
      if (api === 'engineering_design_python' || api === 'engineering_design_study') {
        const { runIsolatedPython } = await import('./isolatedSweep')
        const result = await runIsolatedPython({ bytes, name }, args.code as string,
          `${target.project_id}:${target.run_id}`, { signal, onProgress, solver: true, timeoutMs: api === 'engineering_design_study' ? 290_000 : 120_000 })
        return { ...await encode(result.bytes), geometry_count: result.geometry_count, geometry_types: result.geometry_types,
          geometries: result.geometries, stdout: result.stdout, value: result.value, profile: result.profile,
          model_summary: result.model_summary, summary_error: result.summary_error, solver_launches: result.solver_launches }
      }
      if (api === 'engineering_design_comp_mass') {
        const { inspectCompMass } = await import('./isolatedSweep')
        return await inspectCompMass({ bytes, name }, args.options as CompMassOptions, { signal })
      }
      if (api === 'engineering_design_candidate_create') {
        if (!Array.isArray(args.operations) || args.operations.length < 1 || args.operations.length > MAX_OPERATIONS) {
          return fail('INVALID_ARGUMENT', `One to ${MAX_OPERATIONS} typed operations are required.`)
        }
        // Everything the worker measured travels with the receipt: dropping a field here
    // silently hides warnings and the measured planform from the caller.
    const buildExtras = (result: { already_at_value?: string[]; warnings?: string[]
      planform?: unknown[]; totals?: unknown[]; changed_after_write?: unknown[]; changed_after_write_airfoil?: unknown[] }) => ({
      ...(result.already_at_value ? { already_at_value: result.already_at_value } : {}),
      ...(result.warnings ? { warnings: result.warnings } : {}),
      ...(result.planform ? { planform: result.planform } : {}),
      ...(result.totals ? { totals: result.totals } : {}),
      ...(result.changed_after_write ? { changed_after_write: result.changed_after_write } : {}),
      ...(result.changed_after_write_airfoil ? { changed_after_write_airfoil: result.changed_after_write_airfoil } : {}),
    })
    const { buildIsolatedDesign, previewIsolatedDesign } = await import('./isolatedSweep')
        // Ask for the native tessellation in the same worker run so the viewport can
        // show every candidate as it is built, without a second job.
        const result = await buildIsolatedDesign({ bytes, name }, args.operations as DesignOperation[], { display: true, signal })
        const snapshot = await encode(result.bytes)
        if (snapshot.snapshot_sha256 !== result.snapshotSha256) throw new Error('Candidate bytes failed integrity verification')
        if (result.meshes) {
          // Capture the actual frozen source, independent of the tab's live model.
          const base = await previewIsolatedDesign({ bytes, name }, { signal }).catch(error => {
            if (/no previewable native surfaces/i.test(String(error))) return { meshes: [] }
            throw error
          })
          const { useCandidateApply } = await import('./candidateApply')
          useCandidateApply.getState().clearUndo()
          const { useCandidateView } = await import('./candidateView')
          useCandidateView.getState().show({
            label: typeof args.label === 'string' && args.label ? args.label : name || 'candidate',
            digest: result.snapshotSha256,
            meshes: result.meshes,
            baseMeshes: base.meshes,
            geometryMeshes: result.geometry_meshes,
            snapshot: { snapshot_sha256: result.snapshotSha256, ...(snapshot.snapshot_base64 ? { snapshot_base64: snapshot.snapshot_base64 } : {}) },
          })
        }
        // A blank *candidate base* says nothing about the active model. Building
        // or iterating a candidate is preview-only, even after an explicit open.
        return { ...snapshot, ...buildExtras(result), readback: result.readback, geometry_count: result.geometryCount }
      }
      if (api === 'engineering_design_candidate_inspect') {
        const query = args.query as DesignInspection
        // The worker is the source of truth for exact-name resolution, station
        // scope and optional fields; don't synthesize a partial cache receipt.
        const { inspectIsolatedDesign } = await import('./isolatedSweep')
        return await inspectIsolatedDesign({ bytes, name }, query, { signal })
      }
      if (api === 'engineering_design_candidate_preview') {
        const [{ previewIsolatedDesign }, { showCandidatePreview }] = await Promise.all([
          import('./isolatedSweep'), import('./designPreview'),
        ])
        const preview = await previewIsolatedDesign({ bytes, name }, { signal })
        if (preview.snapshotSha256 !== args.snapshot_sha256) throw new Error('Preview did not match the requested candidate')
        const displayed = showCandidatePreview(preview.meshes, name, preview.snapshotSha256)
        return { shown: true, snapshot_sha256: preview.snapshotSha256, ...displayed }
      }
      return await startIsolatedAnalysis(target, async () => ({ bytes, name }),
        args.conditions as IsolatedSweepConditions, args.analysis_settings as SweepSettings | undefined,
        { snapshot_sha256: args.snapshot_sha256, solver_build: args.solver_build })
    } catch (error) {
      if (error instanceof SnapshotCacheMiss) return fail('SNAPSHOT_MISS', error.message)
      return { ...fail(api === 'engineering_design_candidate_create' ? 'BUILD_FAILED' :
        api === 'engineering_design_candidate_inspect' ? 'INSPECTION_FAILED' :
        api === 'engineering_design_candidate_preview' ? 'PREVIEW_FAILED' : 'ANALYSIS_START_FAILED',
        error instanceof Error
          ? `${error.message}${error.stack ? ` | ${error.stack.split('\n').slice(0, 3).join(' <- ')}` : ''}`
          : 'The isolated worker could not complete its request.'),
        ...(['engineering_design_python', 'engineering_design_study'].includes(api) && error instanceof Error && 'solver_launches' in error
          ? { solver_launches: error.solver_launches } : {}),
      }
    }
  }
  // Forward design starts from an empty vehicle, so promoting it must create the
  // new model rather than edit whatever the tab currently holds.
  if (api === 'engineering_design_candidate_apply_new_model') {
    const service = createBrowserModelingService()
    let cleared = false
    try {
      const candidate = await decode(args, target)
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
      if (error instanceof SnapshotCacheMiss) return fail('SNAPSHOT_MISS', error.message)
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
    const [base, candidate] = await Promise.all([decode(args.base as Record<string, unknown>, target), decode(args, target)])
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
    if (error instanceof SnapshotCacheMiss) return fail('SNAPSHOT_MISS', error.message)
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
  let bytes: Uint8Array<ArrayBuffer>
  try {
    bytes = state.snapshot.snapshot_base64
      ? Uint8Array.from(atob(state.snapshot.snapshot_base64), char => char.charCodeAt(0))
      : candidateSnapshots.get(state.snapshot.snapshot_sha256)
  } catch (error) {
    if (error instanceof SnapshotCacheMiss) return { ok: false, code: 'SNAPSHOT_MISS', message: 'The candidate snapshot expired; build it again before opening.' }
    throw error
  }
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
