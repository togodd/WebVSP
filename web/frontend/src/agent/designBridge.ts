import { effectGuard } from './effectGuard'
import { solverBuild } from '../api/solverBuild'
import { readVspaeroCase } from '../api/vspaeroRunFiles'
import { captureAgentDesignSnapshot, saveWorkspaceModel, WasmEngineError, workspaceEngineFs } from '../api/wasmEngine'
import { resolveCandidateBytes } from '../kernel/transport/candidateArtifacts'
import { normalizeParmDiff } from '../kernel/transport/contractAdapter'
import { base64ToBytes, bytesToBase64, sha256Hex } from '../lib/crypto'
import { createBrowserModelingService, ModelingError, type ModelIdentity } from '../modeling'
import { viewportEnabled } from '../viewport/renderPolicy'
import { openWorkspaceModel } from '../workspace/openWorkspaceModel'
import { applyGuardedCandidate, CandidateConflict, saveDesignCopy, useCandidateApply, type ApplyBase } from './candidateApply'
import { useCandidateView } from './candidateView'
import { AgentHttpError, fetchBoundedBytes } from './httpClient'
import { serializeWorkerError } from './isolated/workerErrors'
import {
  buildIsolatedDesign,
  captureBlankDesignBase,
  inspectIsolatedDesign,
  previewIsolatedDesign,
  renderIsolatedViews,
  runIsolatedNativeAnalysis,
  runIsolatedPython,
  snapshotVspaeroMeta,
  type DesignInspection,
  type DesignOperation,
} from './isolatedSweep'
import { candidateSnapshots, SnapshotCacheMiss } from './snapshotStore'
import { useAgent } from './store'
import type { BrowserRunTarget } from './workspaceBridge'

const MAX_BYTES = 32 * 1024 * 1024
// Small snapshots stay inline; larger ones are fetched in bounded chunks from
// the page's content-addressed cache.
const INLINE_BYTES = 3 * 1024 * 1024
const SNAPSHOT_CHUNK_BYTES = 1024 * 1024
const MAX_OPERATIONS = 128 // Keep in sync with design/limits.py.
const fail = (code: string, message: string, effect_state: 'no_change' | 'committed' | 'unknown' = 'no_change') => ({
  ok: false, code, message, effect_state,
})

// Content-addressed map of live baselines captured by engineering_design_snapshot
// so subsequent engineering_design_candidate_create calls retain exact patch_edit applyBase & STALE_BASE guard.
const capturedLiveBases = new Map<string, ApplyBase>()
function rememberLiveBase(sha: string, base: ApplyBase) {
  capturedLiveBases.set(sha, base)
  if (capturedLiveBases.size > 8) {
    const oldest = capturedLiveBases.keys().next().value
    if (oldest) capturedLiveBases.delete(oldest)
  }
}

async function encode(bytes: Uint8Array<ArrayBuffer>, knownSha256?: string) {
  if (!bytes.byteLength || bytes.byteLength > MAX_BYTES) throw new Error('Snapshot is empty or exceeds the 32 MiB Agent transport limit')
  const snapshot_sha256 = await candidateSnapshots.put(bytes)
  if ((knownSha256 && snapshot_sha256 === knownSha256) || bytes.byteLength > INLINE_BYTES) {
    return { snapshot_sha256, snapshot_size: bytes.byteLength, snapshot_cache_protocol: 2 }
  }
  return { snapshot_base64: bytesToBase64(bytes), snapshot_sha256, snapshot_size: bytes.byteLength, snapshot_cache_protocol: 1 }
}

async function decode(args: Record<string, unknown>, target: BrowserRunTarget, signal?: AbortSignal) {
  signal?.throwIfAborted()
  const { snapshot_base64, snapshot_sha256 } = args
  if (typeof snapshot_sha256 === 'string' && /^[a-f0-9]{64}$/.test(snapshot_sha256) && snapshot_base64 === undefined) {
    try { return candidateSnapshots.get(snapshot_sha256) }
    catch (error) { if (!(error instanceof SnapshotCacheMiss) || typeof args.snapshot_artifact !== 'string') throw error }
    const path = `/api/projects/${encodeURIComponent(target.project_id)}/artifacts/${encodeURIComponent(args.snapshot_artifact as string)}/raw`
    const bytes = await fetchBoundedBytes(path, MAX_BYTES, { signal }, 'Snapshot exceeds 32 MiB').catch((error) => {
      if (error instanceof AgentHttpError) throw new Error('Frozen snapshot artifact unavailable')
      throw error
    })
    await candidateSnapshots.put(bytes, snapshot_sha256)
    return bytes
  }
  if (typeof snapshot_base64 !== 'string' || !snapshot_base64 || snapshot_base64.length > 4 * Math.ceil(MAX_BYTES / 3) ||
      typeof snapshot_sha256 !== 'string' || !/^[a-f0-9]{64}$/.test(snapshot_sha256)) throw new Error('Invalid native snapshot')
  const bytes = base64ToBytes(snapshot_base64)
  if (!bytes.byteLength || bytes.byteLength > MAX_BYTES || await sha256Hex(bytes) !== snapshot_sha256) throw new Error('Snapshot failed integrity verification')
  await candidateSnapshots.put(bytes, snapshot_sha256)
  return bytes
}

/** These routes are called only by the browser bridge after it checks the run target. */
export async function runAgentDesign(api: string, target: BrowserRunTarget, args: Record<string, unknown>, signal?: AbortSignal,
  onProgress?: (progress: import('./isolated/types').NativeProgress) => void) {
  if (api === 'engineering_design_fltk_files') {
    return readVspaeroCase(await workspaceEngineFs(), String(args.polar_path), String(args.snapshot_sha256), snapshotVspaeroMeta, signal)
  }
  if (api === 'engineering_design_solver_build') return { solver_build: await solverBuild() }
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
      return { data_base64: bytesToBase64(chunk), eof: end >= size, size }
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
      const encoded = await encode(snapshot.bytes)
      rememberLiveBase(encoded.snapshot_sha256, {
        identity: before.identity,
        revision: after.context.engineRevision,
        bytes: snapshot.bytes,
      })
      return { identity: before.identity, context: after.context, model_name: after.fileName,
        geometry_count: after.geometries.length, geometry_types, ...encoded }
    } finally { service.close() }
  }
  if (api === 'engineering_design_blank_base') {
    try {
      const blank = await captureBlankDesignBase({ signal })
      if (blank.geometry_count !== 0) throw new Error('A new isolated model unexpectedly contains geometry')
      return { geometry_count: 0, geometry_types: blank.geometry_types, ...await encode(blank.bytes) }
    } catch (error) {
      return fail('BLANK_BASE_FAILED', error instanceof Error ? error.message : 'The isolated engine could not create a new model.')
    }
  }
  if (api === 'engineering_design_candidate_create' ||
      api === 'engineering_design_candidate_inspect' || api === 'engineering_design_python' || api === 'engineering_design_study' || api === 'engineering_design_native_analysis' || api === 'engineering_design_render_views') {
    try {
      const bytes = await decode(args, target, signal)
      const name = typeof args.model_name === 'string' ? args.model_name : ''
      if (api === 'engineering_design_render_views') {
        const snapshotRef = typeof args.snapshot_ref === 'string' ? args.snapshot_ref : undefined
        const reqTile = typeof args.tile === 'number' && Number.isInteger(args.tile) ? args.tile : undefined
        const rawFb = args.frame_bounds as { min?: unknown; max?: unknown; mode?: unknown } | undefined
        const isNumOrNull = (v: unknown) => v === null || (typeof v === 'number' && Number.isFinite(v))
        const fbMode = rawFb?.mode === 'union' ? 'union' : 'exact'
        const frameBounds: import('../viewport/renderEngineeringViews').RenderFrameBounds | undefined =
          rawFb && typeof rawFb === 'object'
          && Array.isArray(rawFb.min) && rawFb.min.length === 3
          && Array.isArray(rawFb.max) && rawFb.max.length === 3
          && (
            fbMode === 'union'
              ? rawFb.min.every(isNumOrNull) && rawFb.max.every(isNumOrNull)
              : rawFb.min.every(v => typeof v === 'number' && Number.isFinite(v))
                && rawFb.max.every(v => typeof v === 'number' && Number.isFinite(v))
                && (rawFb.min[0] as number) <= (rawFb.max[0] as number)
                && (rawFb.min[1] as number) <= (rawFb.max[1] as number)
                && (rawFb.min[2] as number) <= (rawFb.max[2] as number)
          )
          ? {
              min: rawFb.min as [number | null, number | null, number | null],
              max: rawFb.max as [number | null, number | null, number | null],
              mode: fbMode,
            }
          : undefined
        const alphaBg = Boolean(args.alpha_bg)
        const { bytes: png, ...view } = await renderIsolatedViews(
          { bytes, name },
          args.annotations as import('../viewport/renderEngineeringViews').ViewAnnotations,
          { signal, snapshotRef, modelLabel: name, tile: reqTile, frameBounds, alphaBg },
        )
        const encoded = await encode(png)
        return { ...view, image: { name: 'engineering-views.png',
          snapshot_sha256: encoded.snapshot_sha256, snapshot_base64: encoded.snapshot_base64, snapshot_size: encoded.snapshot_size } }
      }
      if (api === 'engineering_design_native_analysis') {
        const result = await runIsolatedNativeAnalysis({ bytes, name }, args.options as import('./isolated/types').NativeAnalysisOptions, { signal, onProgress })
        return { ...result, products: await Promise.all(result.products.map(async product => {
          const encoded = await encode(product.bytes)
          return { name: product.name, snapshot_sha256: encoded.snapshot_sha256,
            snapshot_size: encoded.snapshot_size, snapshot_base64: encoded.snapshot_base64 }
        })) }
      }
      if (api === 'engineering_design_python' || api === 'engineering_design_study') {
        const inputSha = typeof args.snapshot_sha256 === 'string' ? args.snapshot_sha256 : undefined
        const components = Array.isArray(args.components)
          ? (args.components as import('./isolated/types').StagedComponentFile[])
          : undefined
        const result = await runIsolatedPython({ bytes, name }, args.code as string,
          `${target.project_id}:${target.run_id}`, {
            signal,
            onProgress,
            solver: Number(args.max_solver_launches) > 0,
            max_solver_launches: Number(args.max_solver_launches ?? 0),
            components,
            timeoutMs: api === 'engineering_design_study' ? 290_000 : 120_000,
          })
        return { ...await encode(result.bytes, inputSha), serialized_base_sha256: result.serializedBaseSha256, geometry_count: result.geometry_count, geometry_types: result.geometry_types,
          geometries: result.geometries, stdout: result.stdout, value: result.value, profile: result.profile,
          model_summary: result.model_summary, summary_error: result.summary_error, parameter_readback: result.parameter_readback,
          solver_launches: result.solver_launches }
      }

      if (api === 'engineering_design_candidate_create') {
        if (!Array.isArray(args.operations) || args.operations.length < 1 || args.operations.length > MAX_OPERATIONS) {
          return fail('INVALID_ARGUMENT', `One to ${MAX_OPERATIONS} typed operations are required.`)
        }
        // Everything the worker measured travels with the receipt: dropping a field here
    // silently hides warnings and the measured planform from the caller.
    const buildExtras = (result: { already_at_value?: string[]; warnings?: string[]
      planform?: unknown[]; totals?: unknown[]; changed_after_write?: unknown[]; changed_after_write_airfoil?: unknown[]
      adv_link_readback?: unknown[]; configuration_counts?: Record<string, number> }) => ({
      ...(result.already_at_value ? { already_at_value: result.already_at_value } : {}),
      ...(result.warnings ? { warnings: result.warnings } : {}),
      ...(result.planform ? { planform: result.planform } : {}),
      ...(result.totals ? { totals: result.totals } : {}),
      ...(result.adv_link_readback ? { adv_link_readback: result.adv_link_readback } : {}),
      ...(result.configuration_counts ? { configuration_counts: result.configuration_counts } : {}),
      ...(result.changed_after_write ? { changed_after_write: result.changed_after_write } : {}),
      ...(result.changed_after_write_airfoil ? { changed_after_write_airfoil: result.changed_after_write_airfoil } : {}),
    })
        const inputSha = typeof args.snapshot_sha256 === 'string' ? args.snapshot_sha256 : ''
        const frozenLiveBase = inputSha ? capturedLiveBases.get(inputSha) : undefined
        // Ask for the native tessellation in the same worker run so the viewport can
        // show every candidate as it is built, without a second job.
        const result = await buildIsolatedDesign({ bytes, name }, args.operations as DesignOperation[], { display: viewportEnabled(globalThis.location?.search ?? ''), signal })
        const snapshot = await encode(result.bytes)
        if (snapshot.snapshot_sha256 !== result.snapshotSha256) throw new Error('Candidate bytes failed integrity verification')
        // Propagate original frozen live baseline across multi-step derived candidates (live -> cand1 -> cand2)
        if (frozenLiveBase) rememberLiveBase(result.snapshotSha256, frozenLiveBase)
        if (result.meshes) {
          // Capture the actual frozen source, independent of the tab's live model.
          const base = await previewIsolatedDesign({ bytes, name }, { signal }).catch(error => {
            if (/no previewable native surfaces/i.test(String(error))) return { meshes: [] }
            throw error
          })
          const resultExtra = result as unknown as Record<string, unknown>
          const parmDiff = normalizeParmDiff({
            readback: result.readback,
            parm_diff: resultExtra.parm_diff,
            adv_link_readback: resultExtra.adv_link_readback,
          })
          const advLinkCount = Number(result.configuration_counts?.adv_links ?? 0)
          const hasAdvLinks = Boolean(resultExtra.has_adv_links) ||
            advLinkCount > 0 ||
            (Array.isArray(resultExtra.adv_link_readback) && resultExtra.adv_link_readback.length > 0) ||
            (Array.isArray(result.warnings) && result.warnings.some((w) => /advlink/i.test(String(w))))
          signal?.throwIfAborted()
          useCandidateView.getState().show({
            label: typeof args.label === 'string' && args.label ? args.label : name || 'candidate',
            digest: result.snapshotSha256,
            meshes: result.meshes,
            baseMeshes: base.meshes,
            geometryMeshes: result.geometry_meshes,
            snapshot: {
              snapshot_sha256: result.snapshotSha256,
              applyMode: frozenLiveBase ? 'patch_edit' : 'full_model',
              ...(frozenLiveBase ? {
                applyBase: frozenLiveBase,
                baseEpoch: frozenLiveBase.identity.modelEpoch,
                baseRevision: frozenLiveBase.revision,
              } : {}),
              ...(snapshot.snapshot_base64 ? { snapshot_base64: snapshot.snapshot_base64 } : {}),
              ...(hasAdvLinks ? { hasAdvLinks: true } : {}),
              ...(parmDiff.length ? { parmDiff } : {}),
            },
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
        return await inspectIsolatedDesign({ bytes, name }, query, { signal })
      }
      throw new Error('Unknown isolated design operation')
    } catch (error) {
      if (error instanceof SnapshotCacheMiss) return fail('SNAPSHOT_MISS', error.message)
      const { error: message, retire: _retire, ...failure } = serializeWorkerError(error)
      const code = failure.code ?? (api === 'engineering_design_candidate_create' ? 'BUILD_FAILED' :
        api === 'engineering_design_candidate_inspect' ? 'INSPECTION_FAILED' : 'ISOLATED_OPERATION_FAILED')
      return { ...fail(code, message || 'The isolated worker could not complete its request.'),
        stage: 'transport', retryable: false,
        next_action: 'Inspect the frozen model and effective inputs or reconnect the original browser tab.',
        ...failure }
    }
  }
  if (api !== 'engineering_design_candidate_apply') return fail('INVALID_ARGUMENT', 'Unknown design operation.')
  const identity = args.identity as ModelIdentity | undefined
  const revision = args.base_revision
  const mode = args.apply_mode
  if (!identity || identity.sessionId !== target.session_id || typeof identity.modelEpoch !== 'string' ||
      typeof revision !== 'number' || !Number.isSafeInteger(revision) || revision < 0 ||
      (mode !== 'patch_edit' && mode !== 'full_model') || !args.base || typeof args.base !== 'object') {
    return fail('INVALID_ARGUMENT', 'A bound model identity, revision and base snapshot are required.')
  }
  let base: Uint8Array<ArrayBuffer>, candidate: Uint8Array<ArrayBuffer>
  try {
    [base, candidate] = await Promise.all([decode(args.base as Record<string, unknown>, target), decode(args, target)])
  } catch (error) {
    return fail(error instanceof SnapshotCacheMiss ? 'SNAPSHOT_MISS' : 'INVALID_ARGUMENT',
      error instanceof Error ? error.message : 'Unable to verify snapshots before applying.')
  }
  try {
    return await applyGuardedCandidate({ identity, revision, bytes: base }, candidate, {
      snapshot_sha256: String(args.snapshot_sha256),
      candidate_ref: typeof args.candidate_ref === 'string' ? args.candidate_ref : undefined,
      applyMode: mode,
    }, effectGuard(target.project_id), target.run_id)
  } catch (error) {
    if (error instanceof CandidateConflict || error instanceof ModelingError) return fail('STALE_BASE', error.message)
    if (error instanceof WasmEngineError && error.outcome === 'not_written') {
      return fail(error.code ?? 'APPLY_UNAVAILABLE', error.message)
    }
    return fail('OUTCOME_UNKNOWN', 'The live write could not be confirmed. Inspect the model before continuing.', 'unknown')
  }
}


/**
 * Save the shown candidate to /work as a standalone .vsp3 copy WITHOUT touching or replacing
 * the user's live model in the canvas.
 */
export async function saveCandidateCopyOnly(): Promise<{ ok: boolean; path?: string; message?: string; code?: string }> {
  const check = effectGuard()
  const state = useCandidateView.getState()
  if (!state.snapshot || !state.label) return { ok: false, message: 'No candidate is being shown.' }
  let bytes: Uint8Array<ArrayBuffer>
  try {
    bytes = await resolveCandidateBytes(state.snapshot, useAgent.getState().projectId)
  } catch (error) {
    if (error instanceof SnapshotCacheMiss) return { ok: false, code: 'SNAPSHOT_MISS', message: 'The candidate snapshot expired; build it again before saving.' }
    throw error
  }
  try {
    await check('save_candidate')
    const path = await saveDesignCopy(bytes, state.label)
    return { ok: true, path }
  } catch (error) {
    return { ok: false, message: error instanceof Error ? error.message : String(error) }
  }
}

/**
 * Open the candidate the Agent is showing as a real, editable model in the tab.
 *
 * It is written into the workspace and opened through the same path as Files > Open, so
 * OpenVSP's own screens, the geometry tree and picking all work. The file exists, so the
 * user can keep editing and save with Ctrl+S; nothing overwrites an existing file.
 */
export async function openCandidateAsModel(): Promise<{ ok: boolean; path?: string; message?: string; code?: string }> {
  const check = effectGuard()
  const state = useCandidateView.getState()
  if (!state.snapshot || !state.label) return { ok: false, message: 'No candidate is being shown.' }
  let bytes: Uint8Array<ArrayBuffer>
  try {
    bytes = await resolveCandidateBytes(state.snapshot, useAgent.getState().projectId)
  } catch (error) {
    if (error instanceof SnapshotCacheMiss) return { ok: false, code: 'SNAPSHOT_MISS', message: 'The candidate snapshot expired; build it again before opening.' }
    throw error
  }
  try {
    await check('open_model')
    await check('save_candidate')
    const path = await saveDesignCopy(bytes, state.label)
    await check('open_model')
    await openWorkspaceModel(path)
    useCandidateApply.getState().clearUndo()
    useCandidateView.getState().markOpened(path)
    return { ok: true, path }
  } catch (error) {
    return { ok: false, message: error instanceof Error ? error.message : String(error) }
  }
}

/** Save the live model back to the file the candidate was opened from. */
export async function saveCandidateModel(path: string): Promise<{ ok: boolean; path?: string; message?: string }> {
  try {
    await effectGuard()('overwrite')
    await saveWorkspaceModel(path)
    return { ok: true, path }
  } catch (error) {
    return { ok: false, message: error instanceof Error ? error.message : String(error) }
  }
}
