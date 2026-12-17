import { describe, expect, it } from 'vitest'
import type { ProviderCatalogItem } from '../../agent/workbench/api3'
import { selectSelectableModelGroups } from './composerModelSelection'

function makeProvider(overrides: Partial<ProviderCatalogItem> & { id: string }): ProviderCatalogItem {
  return {
    name: overrides.id,
    kind: 'openai_compat',
    base_url: 'http://intranet.local/v1',
    default_model: '',
    enabled: true,
    active: false,
    builtin: false,
    key_present: false,
    key_hint: '',
    fixed: false,
    models: [],
    ...overrides,
  }
}

describe('ComposerModelBar — selectable model filtering (P2-4)', () => {
  it('does NOT synthesize a default_model entry when explicit models exist and all are disabled', () => {
    const groups = selectSelectableModelGroups([
      makeProvider({
        id: 'gw_a',
        name: 'GW A',
        enabled: true,
        default_model: 'qwen3',
        models: [
          { id: 'qwen3', label: 'qwen3', context_window: 16_384, capabilities: ['chat', 'tools'], enabled: false },
        ],
      }),
    ])
    expect(groups).toEqual([])
  })

  it('exposes only enabled models from a mixed gateway catalog', () => {
    const groups = selectSelectableModelGroups([
      makeProvider({
        id: 'gw_a',
        name: 'GW A',
        enabled: true,
        default_model: 'qwen3',
        models: [
          { id: 'qwen3', label: 'qwen3', context_window: 16_384, capabilities: ['chat', 'tools'], enabled: false },
          { id: 'deepseek-v4', label: 'DeepSeek V4', context_window: 131_072, capabilities: ['chat', 'tools'], enabled: true },
        ],
      }),
    ])
    expect(groups).toHaveLength(1)
    expect(groups[0]?.models.map((m) => m.id)).toEqual(['deepseek-v4'])
  })

  it('retains default_model fallback only for legacy/minimal gateways with an empty model catalog', () => {
    const groups = selectSelectableModelGroups([
      makeProvider({
        id: 'legacy_gw',
        name: 'Legacy GW',
        enabled: true,
        default_model: 'legacy-chat',
        models: [],
      }),
      makeProvider({
        id: 'disabled_gw',
        name: 'Disabled GW',
        enabled: false,
        default_model: 'never-shown',
        models: [],
      }),
    ])
    expect(groups).toHaveLength(1)
    expect(groups[0]?.provider.id).toBe('legacy_gw')
    expect(groups[0]?.models.map((m) => m.id)).toEqual(['legacy-chat'])
  })
})
