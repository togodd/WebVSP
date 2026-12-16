import { describe, expect, it } from 'vitest'
import type { CatalogModel } from '../../agent/workbench/api3'
import {
  createProviderDraftGuard,
  mergeFetchedModelsIntoDraft,
  toDraftRow,
  type DraftModelRow,
} from './providerDraftGuard'

function makeModel(overrides: Partial<CatalogModel> & { id: string }): CatalogModel {
  return {
    label: overrides.id,
    context_window: 131_072,
    capabilities: ['chat', 'tools'],
    ...overrides,
  }
}

describe('providerDraftGuard — cross-gateway fetch & per-row probe isolation', () => {
  it('P1-1: drops late fetchModels response from gateway A after switching to gateway B', () => {
    const guard = createProviderDraftGuard()
    guard.switchGateway('gw_a')
    const draftB: DraftModelRow[] = [toDraftRow(makeModel({ id: 'gamma', label: 'Gamma', context_window: 65_536 }))]

    // Start fetching models on gateway A, then switch to gateway B before A resolves.
    const fetchA = guard.beginFetch()
    guard.switchGateway('gw_b')

    let activeDraft = draftB
    if (guard.isFetchCurrent(fetchA)) {
      activeDraft = mergeFetchedModelsIntoDraft(activeDraft, [
        makeModel({ id: 'from_A' }),
        makeModel({ id: 'alpha' }),
      ])
    }

    expect(guard.isFetchCurrent(fetchA)).toBe(false)
    expect(activeDraft.map((m) => m.id)).toEqual(['gamma'])
  })

  it('P1-1: merges fetched models into the latest draft without losing in-flight user edits or row keys', () => {
    const rowAlpha = toDraftRow(
      makeModel({
        id: 'alpha',
        label: 'Custom Alpha',
        context_window: 65_536,
        context_window_manual: true,
      }),
    )
    const rowManual = toDraftRow(
      makeModel({
        id: 'local-added',
        label: 'Local Added',
        context_window: 32_768,
      }),
    )

    const merged = mergeFetchedModelsIntoDraft(
      [rowAlpha, rowManual],
      [
        makeModel({ id: 'alpha', context_window: 262_144 }),
        makeModel({ id: 'beta' }),
      ],
    )

    expect(merged.map((m) => m.id)).toEqual(['alpha', 'beta', 'local-added'])
    expect(merged[0]._rowKey).toBe(rowAlpha._rowKey)
    expect(merged[0].label).toBe('Custom Alpha')
    expect(merged[0].context_window).toBe(65_536)
    expect(merged[2]._rowKey).toBe(rowManual._rowKey)
  })

  it('P2-9: editing model beta while alpha probe is pending keeps alpha probe valid', () => {
    const guard = createProviderDraftGuard()
    guard.switchGateway('gw_a')
    const alpha = toDraftRow(makeModel({ id: 'alpha' }))
    const beta = toDraftRow(makeModel({ id: 'beta' }))

    const alphaProbe = guard.beginRowProbe(alpha._rowKey)
    const betaProbe = guard.beginRowProbe(beta._rowKey)

    // User edits beta's model ID while alpha's test is still in flight.
    guard.invalidateRowProbe(beta._rowKey)

    expect(guard.isRowProbeCurrent(alphaProbe)).toBe(true)
    expect(guard.isRowProbeCurrent(betaProbe)).toBe(false)

    // Editing alpha's own ID invalidates alpha's probe.
    guard.invalidateRowProbe(alpha._rowKey)
    expect(guard.isRowProbeCurrent(alphaProbe)).toBe(false)
  })

  it('invalidates both in-flight fetches and all row probes when connection config changes or gateway switches', () => {
    const guard = createProviderDraftGuard()
    guard.switchGateway('gw_a')
    const alpha = toDraftRow(makeModel({ id: 'alpha' }))

    const fetch1 = guard.beginFetch()
    const probe1 = guard.beginRowProbe(alpha._rowKey)
    guard.invalidateConnection()
    expect(guard.isFetchCurrent(fetch1)).toBe(false)
    expect(guard.isRowProbeCurrent(probe1)).toBe(false)

    const probe2 = guard.beginRowProbe(alpha._rowKey)
    guard.switchGateway('gw_b')
    expect(guard.isRowProbeCurrent(probe2)).toBe(false)
  })
})
