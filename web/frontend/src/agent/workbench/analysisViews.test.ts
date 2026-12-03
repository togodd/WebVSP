import { describe, expect, it } from 'vitest'
import {
  analysisProducts,
  analysisReceipts,
  analysisFacts,
  hydrateReceipt,
  needsEvidenceArtifact,
} from './analysisViews'
import { aeroProducts } from './aeroViewer'

const sweep = {
  analysis: 'vspaero_sweep',
  artifact_ref: 'sweep-json',
  snapshot_sha256: 'abc',
  cases: [{ alpha_deg: 2, cl: 0.3, cd: 0.02, log10_max_residual: -4 }],
  spanwise: { section_count: 2, sections: [] },
  products: [{ artifact_ref: 'adb', name: 'uav.adb' }],
}

const payload = {
  analysis_count: 2,
  solver_launches: 2,
  batch: [
    { summary: 'sweep', effect: 'committed', analysis: 'vspaero_sweep', digest: sweep, products: sweep.products },
    {
      summary: 'mass', effect: 'committed', analysis: 'comp_mass',
      digest: { analysis: 'comp_mass', artifact_ref: 'mass-json', totals: { wet_area: 4 }, mass_properties: { mass_kg: 2 } },
      products: [],
    },
  ],
}

describe('batch analysis views', () => {
  it('uses each digest as the compact native data source', () => {
    const receipts = analysisReceipts(payload)
    expect(receipts.map((item) => item.analysis)).toEqual(['vspaero_sweep', 'comp_mass'])
    expect(receipts[0].data).toBe(sweep)
    expect(receipts[0].artifact_ref).toBe('sweep-json')
    expect(receipts[1].data).toMatchObject({ totals: { wet_area: 4 } })
  })

  it('keeps a single receipt unchanged', () => {
    expect(analysisReceipts(sweep)).toEqual([sweep])
  })

  it('uses a lone bounded digest as the data source when full data is absent', () => {
    const [receipt] = analysisReceipts({ analysis: 'vspaero_sweep', digest: sweep })
    expect(receipt.data).toBe(sweep)
    expect(receipt.artifact_ref).toBe('sweep-json')
    expect(receipt.products).toEqual(sweep.products)
  })

  it('lazily fetches evidence only when spanwise coordinates are absent', () => {
    const [receipt] = analysisReceipts(payload)
    expect(needsEvidenceArtifact(receipt)).toBe(true)
    const hydrated = hydrateReceipt(receipt, {
      data: { spanwise_loads: [{ id: 1, fields: { Yavg: [0, 1], cl: [0.2, 0.1] } }] },
    })
    expect(hydrated.data).toMatchObject({ spanwise_loads: [{ id: 1 }] })
    expect(needsEvidenceArtifact(hydrated)).toBe(false)
  })

  it('aggregates native products across the batch', () => {
    expect(analysisProducts(payload)).toEqual([{ artifact_ref: 'adb', name: 'uav.adb' }])
  })

  it('keeps only the latest artifact when baseline and candidate use the same filename', () => {
    expect(analysisProducts({ batch: [
      { analysis: 'vspaero_sweep', products: [{ artifact_ref: 'base-adb', name: 'case.adb' }] },
      { analysis: 'vspaero_sweep', products: [{ artifact_ref: 'candidate-adb', name: 'case.adb' }] },
    ] })).toEqual([{ artifact_ref: 'candidate-adb', name: 'case.adb' }])
  })

  it('selects the candidate viewer bundle and never mixes same-name solver products', () => {
    const bundle = (id: string, delivery_role: string) => ({ delivery_role, products: [
      { artifact_ref: `${id}-adb`, name: 'case.adb' },
      { artifact_ref: `${id}-cases`, name: 'case.adb.cases' },
      { artifact_ref: `${id}-polar`, name: 'case.polar' },
    ] })
    const candidate = bundle('candidate', 'candidate')
    const [viewer] = aeroProducts({ batch: [candidate, bundle('base', 'base')] })
    expect(viewer.product.artifact_ref).toBe('candidate-adb')
    expect(viewer.casesRef).toBe('candidate-cases')
    expect(viewer.polarRef).toBe('candidate-polar')
  })

  it('reads preserved trim samples and the best point on a bounded grid', () => {
    expect(analysisFacts({ analysis: 'vsp_trim', report: {
      converged: false, configuration: { required_cl: .4 }, best: { x: [3, -6], cl: .3, log10_max_residual: -1.2 },
      rejected_samples: [{}],
    } })).toEqual(expect.arrayContaining([
      { label: 'Target CL', value: '0.4' }, { label: 'δ (°)', value: '-6' },
      { label: 'log10(MaxResidual)', value: '-1.2' }, { label: 'Rejected', value: '1' },
    ]))
    expect(analysisFacts({ analysis: 'vsp_study', report: {
      configuration: { method: 'grid', variables: [{ parameter_ref: 'twist', lower: -4, upper: 2, points: 8 }] },
      metric: 'ld', best: { x: [2], ld: 15.32 },
    } })).toEqual(expect.arrayContaining([
      { label: 'x1 · twist', value: '[-4, 2] · 8 pts' }, { label: 'x1', value: '2' }, { label: 'ld', value: '15.32' },
    ]))
  })
})
