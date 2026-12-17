/**
 * Pure draft-row and async request-guard logic for ProviderSettingsPane.
 * Isolates cross-gateway `fetchModels` responses and per-row model test probes
 * so stale async completions can never overwrite another gateway or wedge sibling rows.
 */
import type { CatalogModel, ProviderCatalogItem } from '../../agent/workbench/api3'

export interface DraftModelRow extends CatalogModel {
  _rowKey: string
}

let draftRowCounter = 1

export function nextDraftRowKey(): string {
  draftRowCounter += 1
  return `mrow_${draftRowCounter}`
}

export function normalizeDraftModel(m: CatalogModel): CatalogModel {
  return {
    id: m.id.trim(),
    label: (m.label || m.id).trim(),
    context_window:
      typeof m.context_window === 'number' && m.context_window >= 8192
        ? Math.round(m.context_window)
        : 131_072,
    max_output_tokens: m.max_output_tokens ?? null,
    capabilities: Array.isArray(m.capabilities) ? m.capabilities : [],
    vision: m.vision ?? 'auto',
    enabled: m.enabled !== false,
    context_window_manual: Boolean(m.context_window_manual),
    supported_reasoning_efforts: m.supported_reasoning_efforts,
  }
}

export function toDraftRow(m: CatalogModel, existingKey?: string): DraftModelRow {
  return {
    ...normalizeDraftModel(m),
    _rowKey: existingKey ?? nextDraftRowKey(),
  }
}

/**
 * Merge newly fetched `/models` rows into the LATEST local draft rows while
 * preserving stable `_rowKey`s, user-edited metadata, unsaved manual rows,
 * and skipping models explicitly removed while the fetch was in flight.
 */
export function mergeFetchedModelsIntoDraft(
  currentRows: DraftModelRow[],
  fetchedModels: CatalogModel[],
  preFetchIds?: ReadonlySet<string>,
): DraftModelRow[] {
  const existingById = new Map<string, DraftModelRow>()
  for (const row of currentRows) {
    const id = row.id.trim()
    if (id && !existingById.has(id)) existingById.set(id, row)
  }
  const merged: DraftModelRow[] = []
  const seen = new Set<string>()
  for (const raw of fetchedModels) {
    const norm = normalizeDraftModel(raw)
    if (!norm.id || seen.has(norm.id)) continue
    seen.add(norm.id)
    const prev = existingById.get(norm.id)
    if (prev) {
      merged.push({
        ...prev,
        context_window:
          prev.context_window_manual || prev.context_window !== 131_072
            ? prev.context_window
            : norm.context_window,
        supported_reasoning_efforts: norm.supported_reasoning_efforts,
      })
    } else if (!preFetchIds?.has(norm.id)) {
      merged.push(toDraftRow(norm))
    }
  }
  for (const prev of currentRows) {
    const id = prev.id.trim()
    if (!id || !seen.has(id)) merged.push(prev)
  }
  return merged
}

/**
 * Merge an initial server provider list with any gateways already saved locally before
 * the initial fetch resolved, so a late empty/older catalog response never drops saved items.
 */
export function mergeInitialProvidersCatalog(
  current: readonly ProviderCatalogItem[],
  fetched: readonly ProviderCatalogItem[],
): ProviderCatalogItem[] {
  if (current.length === 0) return [...fetched]
  const existingIds = new Set(current.map((p) => p.id))
  return [...current, ...fetched.filter((p) => !existingIds.has(p.id))]
}

export interface FetchRequestToken {
  readonly gatewayId: string
  readonly fetchEpoch: number
}

export interface SaveDraftToken {
  readonly gatewayId: string
  readonly draftRevision: number
}

export interface RowProbeToken {
  readonly gatewayId: string
  readonly gatewayProbeEpoch: number
  readonly rowKey: string
  readonly rowEpoch: number
}

export type BusyOpKind = 'fetch' | 'mutation'

export interface ProviderDraftGuard {
  readonly activeGatewayId: () => string
  readonly switchGateway: (gatewayId: string) => void
  readonly markDraftEdited: () => void
  readonly invalidateConnection: () => void
  readonly invalidateRowProbe: (rowKey: string) => void
  readonly beginFetch: () => FetchRequestToken
  readonly isFetchCurrent: (token: FetchRequestToken) => boolean
  readonly beginSave: () => SaveDraftToken
  readonly isSaveDraftUnchanged: (token: SaveDraftToken) => boolean
  readonly beginRowProbe: (rowKey: string) => RowProbeToken
  readonly isRowProbeCurrent: (token: RowProbeToken) => boolean
  readonly beginBusyOp: (kind: BusyOpKind) => number
  readonly endBusyOp: (opId: number) => boolean
  readonly isBusy: () => boolean
}

export function createProviderDraftGuard(): ProviderDraftGuard {
  let activeGateway = ''
  let draftRevision = 0
  let fetchEpoch = 0
  let gatewayProbeEpoch = 0
  let rowProbeEpochs: Record<string, number> = {}
  let nextBusyOpId = 1
  const busyOps = new Map<number, BusyOpKind>()

  const dropFetchBusyOps = () => {
    for (const [id, kind] of busyOps.entries()) {
      if (kind === 'fetch') busyOps.delete(id)
    }
  }

  return {
    activeGatewayId: () => activeGateway,
    switchGateway: (gatewayId: string) => {
      activeGateway = gatewayId
      draftRevision += 1
      fetchEpoch += 1
      gatewayProbeEpoch += 1
      rowProbeEpochs = {}
      dropFetchBusyOps()
    },
    markDraftEdited: () => {
      draftRevision += 1
    },
    invalidateConnection: () => {
      draftRevision += 1
      fetchEpoch += 1
      gatewayProbeEpoch += 1
      dropFetchBusyOps()
    },
    invalidateRowProbe: (rowKey: string) => {
      rowProbeEpochs[rowKey] = (rowProbeEpochs[rowKey] ?? 0) + 1
    },
    beginFetch: () => {
      fetchEpoch += 1
      return { gatewayId: activeGateway, fetchEpoch }
    },
    isFetchCurrent: (token: FetchRequestToken) =>
      activeGateway === token.gatewayId && fetchEpoch === token.fetchEpoch,
    beginSave: () => ({
      gatewayId: activeGateway,
      draftRevision,
    }),
    isSaveDraftUnchanged: (token: SaveDraftToken) =>
      activeGateway === token.gatewayId && draftRevision === token.draftRevision,
    beginRowProbe: (rowKey: string) => {
      const next = (rowProbeEpochs[rowKey] ?? 0) + 1
      rowProbeEpochs[rowKey] = next
      return {
        gatewayId: activeGateway,
        gatewayProbeEpoch,
        rowKey,
        rowEpoch: next,
      }
    },
    isRowProbeCurrent: (token: RowProbeToken) =>
      activeGateway === token.gatewayId &&
      gatewayProbeEpoch === token.gatewayProbeEpoch &&
      rowProbeEpochs[token.rowKey] === token.rowEpoch,
    beginBusyOp: (kind: BusyOpKind) => {
      const id = nextBusyOpId
      nextBusyOpId += 1
      busyOps.set(id, kind)
      return id
    },
    endBusyOp: (opId: number) => {
      busyOps.delete(opId)
      return busyOps.size > 0
    },
    isBusy: () => busyOps.size > 0,
  }
}
