import { describe, expect, it } from 'vitest'
import type { A3Event } from './api3'
import { collectTurnDeliverable } from './delivery'
import type { ToolRecord } from './transcript'

const result = (seq: number, data: Record<string, unknown>): ToolRecord => ({
  kind: 'tool',
  call: { seq: seq - 1, type: 'tool_call', payload: { tool: 'vsp_analyze' }, run_id: 'r', thread_id: 't', created_at: '' } as A3Event,
  result: { seq, type: 'tool_result', payload: { tool: 'vsp_analyze', ok: true, data }, run_id: 'r', thread_id: 't', created_at: '' } as A3Event,
})

describe('turn deliverable aggregation', () => {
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

  it('keeps the latest artifact for duplicate native product names', () => {
    const deliverable = collectTurnDeliverable([
      result(2, { analysis: 'vspaero_sweep', products: [{ artifact_ref: 'base-adb', name: 'case.adb' }] }),
      result(4, { analysis: 'vspaero_sweep', products: [{ artifact_ref: 'candidate-adb', name: 'case.adb' }] }),
    ])
    expect(deliverable?.payload.products).toEqual([{ artifact_ref: 'candidate-adb', name: 'case.adb' }])
  })
})
