import type { CatalogModel, ProviderCatalogItem } from '../../agent/workbench/api3'

export interface SelectableModelGroup {
  provider: ProviderCatalogItem
  models: CatalogModel[]
}

/**
 * Filter enabled intranet gateways and their selectable models for the Composer popover.
 * Only falls back to `default_model` when a legacy/minimal provider has NO explicit model catalog;
 * if explicit models are configured and all are disabled, exposes zero selectable models.
 */
export function selectSelectableModelGroups(
  providers: readonly ProviderCatalogItem[],
  query = '',
): SelectableModelGroup[] {
  const needle = query.trim().toLowerCase()
  return providers
    .filter((p) => p.enabled)
    .map((p) => {
      const catalogModels = Array.isArray(p.models) ? p.models : []
      const list: CatalogModel[] =
        catalogModels.length > 0
          ? catalogModels.filter((m) => m.enabled !== false)
          : p.default_model
            ? [{ id: p.default_model, label: p.default_model, context_window: 131_072, capabilities: [] }]
            : []
      const filtered = needle
        ? list.filter(
            (m) =>
              m.id.toLowerCase().includes(needle) ||
              (m.label || '').toLowerCase().includes(needle) ||
              p.name.toLowerCase().includes(needle),
          )
        : list
      return { provider: p, models: filtered }
    })
    .filter((g) => g.models.length > 0)
}
