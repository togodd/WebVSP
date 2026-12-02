import { captureAnalysisSnapshot } from '../api/wasmEngine'
import { createBrowserModelingService, type ModelIdentity } from '../modeling'
import type { BrowserRunTarget } from './workspaceBridge'

type RunState = { status: 'running' | 'succeeded' | 'failed' | 'cancelled'; result?: unknown; error?: string }
type Snapshot = { bytes: Uint8Array<ArrayBuffer>; name: string }

const sha256 = async (bytes: ArrayBuffer | Uint8Array<ArrayBuffer>) =>
  Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), byte => byte.toString(16).padStart(2, '0')).join('')

// Scope reuse to the actual browser build, not just the public OpenVSP release
// number (which stays the same for local rebuilds). Cache this per page load.
let buildDigest: Promise<string> | undefined
function solverBuild() {
  const assets = new URL(import.meta.env.BASE_URL, window.location.href)
  return buildDigest ??= Promise.all(['wasm/vsp.wasm', 'wasm/vspaero.wasm', 'wasm/vsp.js', 'wasm/vspaero.js', 'program.worker.js'].map(async path => {
    const response = await fetch(new URL(path, assets))
    if (!response.ok) throw new Error(`Could not identify solver asset: ${path}`)
    return sha256(await response.arrayBuffer())
  })).then(digests => sha256(new TextEncoder().encode(digests.join(':')))).catch(error => {
    buildDigest = undefined
    throw error
  })
}

const jobs = new Map<string, { projectId: string; runId: string; controller: AbortController; state: RunState; created: number }>()
const stoppedRuns = new Map<string, number>()
const ownerKey = (target: BrowserRunTarget) => `${target.project_id}:${target.run_id}`
let starting = false

export async function startIsolatedAnalysis(
  target: BrowserRunTarget,
  capture: () => Promise<Snapshot | { ok: false; code: string; message: string }>,
  conditions: import('./isolatedSweep').IsolatedSweepConditions,
  settings?: import('./isolatedSweep').SweepSettings,
  expected?: { snapshot_sha256: unknown; solver_build: unknown },
) {
  const cancelled = () => ({ ok: false, code: 'CANCELLED', message: 'The owning Agent run stopped before analysis dispatch.' })
  for (const [owner, when] of stoppedRuns) if (Date.now() - when > 20 * 60_000) stoppedRuns.delete(owner)
  if (stoppedRuns.has(ownerKey(target))) return cancelled()
  for (const [ref, job] of jobs) if (job.state.status !== 'running' && Date.now() - job.created > 20 * 60_000) jobs.delete(ref)
  while (jobs.size >= 4) {
    const oldest = [...jobs.entries()].find(([, job]) => job.state.status !== 'running')
    if (!oldest) break
    jobs.delete(oldest[0])
  }
  if (starting || jobs.size >= 4 || Array.from(jobs.values()).some(job => job.state.status === 'running')) {
    return { ok: false, code: 'ANALYSIS_BUSY', message: 'An isolated analysis is already running, or the local results cache is full.' }
  }
  starting = true
  try {
    const snapshot = await capture()
    if ('ok' in snapshot) return snapshot
    const [snapshot_sha256, solver_build] = await Promise.all([sha256(snapshot.bytes), solverBuild()])
    if (expected && (snapshot_sha256 !== expected.snapshot_sha256 || solver_build !== expected.solver_build)) {
      return { ok: false, code: 'STALE_BASE', message: 'The frozen model or solver build changed before dispatch. Read the current model and resubmit.' }
    }
    const { runIsolatedSweep } = await import('./isolatedSweep')
    if (stoppedRuns.has(ownerKey(target))) return cancelled()
    const controller = new AbortController()
    const ref = crypto.randomUUID()
    const job = { projectId: target.project_id, runId: target.run_id, controller, state: { status: 'running' } as RunState, created: Date.now() }
    jobs.set(ref, job)
    void runIsolatedSweep(snapshot, conditions, { signal: controller.signal, settings }).then(
      result => { if (job.state.status === 'running') job.state = { status: 'succeeded', result: { ...result, solverBuild: solver_build } } },
      error => { if (job.state.status === 'running') job.state = { status: 'failed', error: error instanceof Error ? error.message : String(error) } },
    )
    return { job_ref: ref, snapshot_sha256, solver_build, model_name: snapshot.name, status: 'running' }
  } finally { starting = false }
}

export async function runAgentAnalysis(api: string, target: BrowserRunTarget, args: Record<string, unknown>) {
  if (api === 'engineering_analysis_stop_run') {
    stoppedRuns.set(ownerKey(target), Date.now())
    let cancelled = 0
    for (const job of jobs.values()) {
      if (job.projectId === target.project_id && job.runId === target.run_id && job.state.status === 'running') {
        job.controller.abort()
        job.state = { status: 'cancelled' }
        cancelled += 1
      }
    }
    return { cancelled }
  }
  if (api === 'engineering_analysis_build') return { solver_build: await solverBuild() }
  if (api === 'engineering_analysis_snapshot' || api === 'engineering_analysis_start') {
    const model = createBrowserModelingService()
    try {
      const identity = args.identity as ModelIdentity
      const capture = async () => {
        const before = await model.model.getInfo(identity)
        if (!before.geometries.length) return { ok: false as const, code: 'AVAILABLE_INPUT_REQUIRED', message: 'Add geometry to the current model before running a scan.' }
        const snapshot = await captureAnalysisSnapshot()
        const after = await model.model.getInfo(identity)
        if (before.context.engineRevision !== after.context.engineRevision || before.fileName !== after.fileName) {
          return { ok: false as const, code: 'STALE_BASE', message: 'The current model changed during capture.' }
        }
        return snapshot
      }
      if (api === 'engineering_analysis_start') {
        const settings = args.settings && typeof args.settings === 'object' && !Array.isArray(args.settings)
          ? args.settings as import('./isolatedSweep').SweepSettings : undefined
        return await startIsolatedAnalysis(target, capture, args.conditions as import('./isolatedSweep').IsolatedSweepConditions,
          settings, { snapshot_sha256: args.snapshot_sha256, solver_build: args.solver_build })
      }
      const snapshot = await capture()
      if ('ok' in snapshot) return snapshot
      const [snapshot_sha256, solver_build] = await Promise.all([sha256(snapshot.bytes), solverBuild()])
      return { snapshot_sha256, solver_build }
    } finally { model.close() }
  }
  const job = jobs.get(String(args.job_ref ?? ''))
  if (job?.projectId !== target.project_id || job.runId !== target.run_id) {
    return { ok: false, code: 'ANALYSIS_JOB_NOT_FOUND', message: 'The browser job is unavailable in this run.' }
  }
  if (api === 'engineering_analysis_cancel' && job.state.status === 'running') {
    job.controller.abort()
    job.state = { status: 'cancelled' }
  }
  return job.state
}
