/** Live transactions keep their capture/write/readback sequence together. Isolated
 * jobs own separate models; control calls must remain available during those jobs.
 * Unknown and legacy calls deliberately stay in the live transaction lane.
 */
export function bridgeLane(api: string): 'live' | 'isolated' | 'control' {
  if (new Set([
    'engineering_design_blank_base', 'engineering_design_candidate_create',
    'engineering_design_candidate_inspect', 'engineering_design_candidate_preview',
    'engineering_design_candidate_analyze', 'engineering_design_comp_mass',
    'engineering_design_python',
    'engineering_design_study',
    'engineering_design_native_analysis',
    'engineering_design_render_views',
  ]).has(api)) return 'isolated'
  if (new Set([
    'engineering_analysis_cancel', 'engineering_analysis_stop_run',
    'engineering_analysis_status', 'engineering_analysis_result',
    'engineering_analysis_build', 'engineering_design_solver_build',
    'engineering_design_snapshot_read',
  ]).has(api)) return 'control'
  return 'live'
}

export class BridgeScheduler {
  private live: Promise<unknown> = Promise.resolve()

  run<T>(api: string, task: () => Promise<T>): Promise<T> {
    if (bridgeLane(api) !== 'live') return Promise.resolve().then(task)
    const next = this.live.then(task, task)
    this.live = next.then(() => undefined, () => undefined)
    return next
  }
}
