import { captureAnalysisSnapshot } from '../api/wasmEngine'
import { createBrowserModelingService, type ModelIdentity } from '../modeling'
import type { BrowserRunTarget } from './workspaceBridge'

type RunState = { status: 'running' | 'succeeded' | 'failed' | 'cancelled'; result?: unknown; error?: string }
const jobs = new Map<string, { projectId: string; runId: string; controller: AbortController; state: RunState; created: number }>()
let starting = false

export async function startIsolatedAnalysis(
  target: BrowserRunTarget,
  capture: () => Promise<{ bytes: Uint8Array<ArrayBuffer>; name: string }>,
  conditions: import('./isolatedSweep').IsolatedSweepConditions,
  settings?: import('./isolatedSweep').SweepSettings,
) {
  for (const [ref, job] of jobs) if (job.state.status !== 'running' && Date.now() - job.created > 20 * 60_000) jobs.delete(ref)
  if (starting || jobs.size >= 32 || Array.from(jobs.values()).some(job => job.state.status === 'running')) {
    return { ok: false, code: 'ANALYSIS_BUSY', message: 'An isolated analysis is already running, or the local results cache is full.' }
  }
  starting = true
  try {
    const snapshot = await capture()
    const { runIsolatedSweep } = await import('./isolatedSweep')
    const digest = await crypto.subtle.digest('SHA-256', snapshot.bytes)
    const snapshot_sha256 = Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('')
    const controller = new AbortController()
    const ref = crypto.randomUUID()
    const job = { projectId: target.project_id, runId: target.run_id, controller, state: { status: 'running' } as RunState, created: Date.now() }
    jobs.set(ref, job)
    void runIsolatedSweep(snapshot, conditions, { signal: controller.signal, settings }).then(
      result => { if (job.state.status === 'running') job.state = { status: 'succeeded', result } },
      error => { if (job.state.status === 'running') job.state = { status: 'failed', error: error instanceof Error ? error.message : String(error) } },
    )
    return { job_ref: ref, snapshot_sha256, model_name: snapshot.name, status: 'running' }
  } finally { starting = false }
}

export async function runAgentAnalysis(api: string, target: BrowserRunTarget, args: Record<string, unknown>) {
  if (api === 'engineering_analysis_snapshot') {
    const model = createBrowserModelingService()
    try {
      const identity = args.identity as ModelIdentity
      await model.model.getInfo(identity)
      const snapshot = await captureAnalysisSnapshot()
      await model.model.getInfo(identity)
      const digest = await crypto.subtle.digest('SHA-256', snapshot.bytes)
      return { snapshot_sha256: Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, '0')).join('') }
    } finally { model.close() }
  }
  if (api === 'engineering_analysis_start') {
    const model = createBrowserModelingService()
    try {
      const identity = args.identity as ModelIdentity
      const before = await model.model.getInfo(identity)
      if (!before.geometries.length) return { ok: false, code: 'AVAILABLE_INPUT_REQUIRED', message: 'Add geometry to the current model before running a scan.' }
      return await startIsolatedAnalysis(target, async () => {
        const snapshot = await captureAnalysisSnapshot()
        await model.model.getInfo(identity)
        return { ...snapshot, name: before.fileName }
      }, args.conditions as import('./isolatedSweep').IsolatedSweepConditions)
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
