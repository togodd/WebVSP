import { describe, expect, it } from 'vitest'
import type { A3Event } from './api3'
import { collectTurnDeliverable, deliverableKpis, workspaceMutationPaths } from './delivery'
import type { ToolRecord } from './transcript'

const result = (seq: number, data: Record<string, unknown>, tool = 'vsp_analyze', ok = true, args = {}): ToolRecord => ({
  kind: 'tool',
  call: { seq: seq - 1, type: 'tool_call', payload: { tool, args }, run_id: 'r', thread_id: 't', created_at: '' } as A3Event,
  result: { seq, type: 'tool_result', payload: { tool, ok, data }, run_id: 'r', thread_id: 't', created_at: '' } as A3Event,
})

describe('turn deliverable aggregation', () => {
  it('refreshes only successful workspace mutations and normalizes affected paths', () => {
    expect(workspaceMutationPaths({ tool: 'workspace_write_text', ok: true, data: { path: 'report.md' } })).toEqual(['/work/report.md'])
    expect(workspaceMutationPaths({ tool: 'workspace_save_candidate', ok: true, data: { path: '/work/candidate.vsp3' } })).toEqual(['/work/candidate.vsp3'])
    expect(workspaceMutationPaths({ tool: 'workspace_mkdir', ok: true, data: { created_paths: ['new'] } })).toEqual(['/work/new'])
    expect(workspaceMutationPaths({ tool: 'workspace_apply_change', ok: true, data: { removed_paths: ['old/a.md'] } })).toEqual(['/work/old/a.md'])
    expect(workspaceMutationPaths({ tool: 'workspace_restore', ok: true, data: { restored_paths: ['/etc/passwd', 'old/a.md'] } })).toEqual(['/work/old/a.md'])
    expect(workspaceMutationPaths({ tool: 'workspace_mkdir', ok: true, data: { path: 'existing', effect_state: 'no_change' } })).toEqual([])
    expect(workspaceMutationPaths({ tool: 'workspace_save_candidate', ok: false })).toBeUndefined()
    expect(workspaceMutationPaths({ tool: 'workspace_read', ok: true })).toBeUndefined()
  })
  it('keeps one latest candidate and merges analyses, images, products and convergence', () => {
    const screenshot = { artifact_ref: 'views', name: 'views.png' }
    const deliverable = collectTurnDeliverable([
      result(2, { candidate_ref: 'old', snapshot_sha256: 'a' }),
      result(4, { candidate_ref: 'new', snapshot_sha256: 'b', model_summary: { geometries: [] } }),
      result(6, { analysis: 'vspaero_sweep', snapshot_sha256: 'b', digest: {
        analysis: 'vspaero_sweep', convergence: { max_log10_residual: -1.4 },
        products: [{ artifact_ref: 'adb', name: 'case.adb' }],
      } }),
      result(8, { view_image: screenshot }),
    ])
    expect(deliverable?.payload.candidate_ref).toBe('new')
    expect(deliverable?.analysisCount).toBe(1)
    expect(deliverable?.productCount).toBe(1)
    expect(deliverable?.residual).toBe(-1.4)
    expect(deliverable?.convergence).toBe('coarse')
    expect(deliverable?.payload.view_image).toEqual(screenshot)
  })

  it('builds a comparison only from recorded comparable rows', () => {
    const deliverable = collectTurnDeliverable([result(2, { metrics: {
      mass_kg: { base: 12, candidate: 11, delta: -1, comparable: true },
      cd: { base: 0.02, candidate: 0.019, comparable: false },
    } })])
    expect(deliverable?.comparison).toEqual([
      { key: 'mass_kg', base: 12, candidate: 11, delta: -1, comparable: true },
      { key: 'cd', base: 0.02, candidate: 0.019, delta: undefined, comparable: false },
    ])
  })

  it('retains different artifacts with duplicate native export filenames', () => {
    const deliverable = collectTurnDeliverable([
      result(2, { analysis: 'vspaero_sweep', products: [{ artifact_ref: 'base-adb', name: 'case.adb' }] }),
      result(4, { analysis: 'vspaero_sweep', products: [{ artifact_ref: 'candidate-adb', name: 'case.adb' }] }),
    ])
    expect(deliverable?.payload.products).toEqual([
      { artifact_ref: 'base-adb', name: 'case.adb' }, { artifact_ref: 'candidate-adb', name: 'case.adb' },
    ])
  })

  it('keeps saved file receipts and failed trim evidence without promoting its snapshot', () => {
    const sha256 = 'a'.repeat(64)
    const deliverable = collectTurnDeliverable([
      result(2, { candidate_ref: 'good', snapshot_sha256: sha256 }, 'vsp_python'),
      result(4, { candidate_ref: 'failed', report: { converged: false, flow_convergence: { max_log10_residual: -0.8 } } }, 'vsp_trim', false),
      result(6, { candidate_ref: 'good', path: 'nested/model.vsp3', durable_sha256: sha256 }, 'workspace_save_candidate'),
      result(8, { file_version: sha256 }, 'workspace_write_text', true, { path: 'report.md' }),
      result(10, { path: '../outside.md' }, 'workspace_write_text'),
    ])
    expect(deliverable?.payload.candidate_ref).toBe('good')
    expect(deliverable?.payload.batch).toMatchObject([{ analysis: 'vsp_trim', report: { converged: false } }])
    expect(deliverable?.savedFiles).toEqual([{ path: '/work/nested/model.vsp3', sha256 }, { path: '/work/report.md', sha256 }])
    expect(deliverable?.convergence).toBe('coarse')
  })

  it('extracts batch-only receipts without requiring a top-level analysis name', () => {
    const deliverable = collectTurnDeliverable([result(2, { batch: [{
      analysis: 'blade_element', digest: { native_fields: [{ fields: { Num_Blade: 3 } }] },
      products: [{ artifact_ref: 'rotor', name: 'rotor.bem' }],
    }] })])
    expect(deliverable?.analysisCount).toBe(1)
    expect(deliverable?.payload.batch).toMatchObject([{ analysis: 'blade_element' }])
  })

  it('builds native and flight KPI groups from measured receipts only', () => {
    const kpis = deliverableKpis({
      length_unit: 'm', model_summary: { wing: { span: 3, area: 1.5, ar: 6, mac: .5 } },
      batch: [
        { analysis: 'comp_mass', digest: { analysis: 'comp_mass', mass_properties: { mass_kg: 12 } } },
        { analysis: 'vspaero_sweep', digest: { analysis: 'vspaero_sweep', reference: { MachStart: .07, BetaStart: 0, ReCref: 600000 },
          cases: [{ alpha_deg: 4, ld: 24.75, cmy: -.001 }] } },
        { analysis: 'vspaero_stability', digest: { analysis: 'vspaero_stability', rows: [{ SM: 11.4 }] } },
        { report: { deflection_deg: -3.2 } },
      ],
    })
    expect(kpis.native.map((item) => item.value)).toEqual(['3.00', '1.50', '6.00 / 0.500', '12.000'])
    expect(kpis.flight.map((item) => item.value)).toEqual(['24.75', '11.40', '-3.20', '-0.0010'])
    expect(kpis.conditions).toContain('M=0.07')
  })
})
