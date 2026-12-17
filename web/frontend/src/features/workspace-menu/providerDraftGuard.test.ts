import { describe, expect, it } from 'vitest'
import type { CatalogModel, ProviderCatalogItem } from '../../agent/workbench/api3'
import {
  createProviderDraftGuard,
  mergeFetchedModelsIntoDraft,
  mergeInitialProvidersCatalog,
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

  it('P1-3: rejects stale save-form reload when user edits name/models or switches gateways mid-save', () => {
    const guard = createProviderDraftGuard()
    guard.switchGateway('gw_a')

    // Case 1: User edits name or deletes a model row while PUT /providers/gw_a is pending.
    const saveToken1 = guard.beginSave()
    const op1 = guard.beginBusyOp('mutation')
    expect(guard.isSaveDraftUnchanged(saveToken1)).toBe(true)
    guard.markDraftEdited()
    expect(guard.isSaveDraftUnchanged(saveToken1)).toBe(false)
    expect(guard.endBusyOp(op1)).toBe(false)
    expect(guard.isBusy()).toBe(false)

    // Case 2: No edits during save -> save response may safely hydrate the form.
    const saveToken2 = guard.beginSave()
    const op2 = guard.beginBusyOp('mutation')
    expect(guard.isSaveDraftUnchanged(saveToken2)).toBe(true)
    expect(guard.endBusyOp(op2)).toBe(false)

    // Case 3: User switches to gw_a while deleting gw_b -> activeGatewayId is no longer gw_b.
    guard.switchGateway('gw_b')
    const delOp = guard.beginBusyOp('mutation')
    guard.switchGateway('gw_a')
    guard.markDraftEdited()
    expect(guard.activeGatewayId()).toBe('gw_a')
    expect(guard.isBusy()).toBe(true)
    expect(guard.endBusyOp(delOp)).toBe(false)
    expect(guard.isBusy()).toBe(false)
  })

  it('P2-2: editing base_url mid-fetch drops stale models AND releases busy without wedging UI', () => {
    const guard = createProviderDraftGuard()
    guard.switchGateway('gw_a')

    const fetchToken = guard.beginFetch()
    const fetchOp = guard.beginBusyOp('fetch')
    expect(guard.isBusy()).toBe(true)

    // User edits API URL before fetchModels resolves -> stale fetch invalidated & busy immediately unlocked!
    guard.invalidateConnection()
    expect(guard.isFetchCurrent(fetchToken)).toBe(false)
    expect(guard.isBusy()).toBe(false)

    // When the stale fetch eventually hits finally { endBusyOp(fetchOp) }, state stays cleanly unbusy.
    expect(guard.endBusyOp(fetchOp)).toBe(false)
    expect(guard.isBusy()).toBe(false)

    // In contrast, an in-flight save mutation remains busy across edits until its own endBusyOp runs.
    const saveOp = guard.beginBusyOp('mutation')
    guard.invalidateConnection()
    expect(guard.isBusy()).toBe(true)
    expect(guard.endBusyOp(saveOp)).toBe(false)
    expect(guard.isBusy()).toBe(false)
  })

  it('P2-3 (round 3): late initial catalog load preserves user draft and newly saved gateway', () => {
    const guard = createProviderDraftGuard()
    const initToken = guard.beginSave()

    // User clicks + Add Gateway and types before initial providers() returns.
    guard.switchGateway('gw_new')
    guard.markDraftEdited()
    expect(guard.isSaveDraftUnchanged(initToken)).toBe(false)

    // If user also saved gw_new before initial catalog returned [], merging must keep gw_new!
    const savedGw: ProviderCatalogItem = {
      id: 'gw_new',
      name: 'My New Gateway',
      kind: 'openai_compat',
      base_url: 'http://new.local/v1',
      default_model: '',
      enabled: true,
      active: false,
      builtin: false,
      key_present: false,
      key_hint: '',
      fixed: false,
      models: [],
    }
    const existingServerGw: ProviderCatalogItem = {
      ...savedGw,
      id: 'gw_srv',
      name: 'Server GW',
    }
    expect(mergeInitialProvidersCatalog([savedGw], []).map((p) => p.id)).toEqual(['gw_new'])
    expect(mergeInitialProvidersCatalog([savedGw], [existingServerGw, savedGw]).map((p) => p.id)).toEqual([
      'gw_new',
      'gw_srv',
    ])
    expect(mergeInitialProvidersCatalog([], [existingServerGw]).map((p) => p.id)).toEqual(['gw_srv'])
  })

  it('P2-6 (round 3): fetchModels does not resurrect a model row deleted while fetch was in flight', () => {
    const alpha = toDraftRow(makeModel({ id: 'alpha', context_window: 65_536 }))
    const beta = toDraftRow(makeModel({ id: 'beta', context_window: 32_768 }))
    const preFetchIds = new Set([alpha.id, beta.id])

    // User deletes beta before fetchModels resolves with [alpha, beta, gamma].
    const afterUserDelete = [alpha]
    const merged = mergeFetchedModelsIntoDraft(
      afterUserDelete,
      [makeModel({ id: 'alpha' }), makeModel({ id: 'beta' }), makeModel({ id: 'gamma' })],
      preFetchIds,
    )
    expect(merged.map((m) => m.id)).toEqual(['alpha', 'gamma'])
    expect(merged[0]?._rowKey).toBe(alpha._rowKey)
    expect(merged[0]?.context_window).toBe(65_536)
  })
})
