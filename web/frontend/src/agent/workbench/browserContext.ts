import { useStore, type ActiveViewSnapshot } from '../../store'
import { agentGeometryInspectV1, callGuarded, engineStatFile } from '../../api/wasmEngine'
import { useCandidateView } from '../candidateView'
import { useModelAssociation } from '../../workspace/modelAssociation'
import { useMirror } from '../../mirror/store'
import { useViewer } from '../../viewer/store'
import { bestLdCase, polarRow } from '../../viewer/adb'
import { peekManualEditDiff, useRelayStore } from '../../domain/relay/relayStore'
import { encodePacket, utf8ByteLength } from '../../lib/packet'
import {
  serializeManualEditDiffForWire,
  serializePinnedParmsForWire,
  supportsPinnedUiContext,
  type WireManualEditDiff,
  type WirePinnedParm,
} from '../../kernel/transport/contractAdapter'

const DIMENSION_KEYS = new Set([
  'TotalSpan', 'TotalProjectedSpan', 'TotalArea', 'TotalAR', 'TotalChord', 'MAC',
  'Sweep', 'Dihedral', 'Length', 'Diameter', 'NumBlade', 'Sym_Planar_Flag',
  'X_Rel_Location', 'Y_Rel_Location', 'Z_Rel_Location',
])

const dimensionCache = new Map<string, {
  revision: number
  epoch: string
  dimensions: Record<string, number>
}>()
export const MAX_DIMENSION_CACHE = 128
let cachedEpoch: string | undefined
let cacheGeneration = 0
export function clearDimensionCache() {
  dimensionCache.clear()
  cachedEpoch = undefined
  cacheGeneration++
}
function cacheSet(key: string, value: { revision: number; epoch: string; dimensions: Record<string, number> }) {
  dimensionCache.delete(key)
  dimensionCache.set(key, value)
  while (dimensionCache.size > MAX_DIMENSION_CACHE) dimensionCache.delete(dimensionCache.keys().next().value!)
}

type InspectionReply = {
  ok?: boolean
  modelEpoch?: string
  parameters?: Array<{ name?: unknown; value?: unknown }>
}

export async function readGeometryDimensions(geometryId: string, revision: number, epoch: string) {
  if (cachedEpoch !== epoch) {
    clearDimensionCache()
    cachedEpoch = epoch
  }
  const generation = cacheGeneration
  const key = `${epoch}:${revision}:${geometryId}`
  const cached = dimensionCache.get(key)
  if (cached?.revision === revision && cached.epoch === epoch) {
    cacheSet(key, cached)
    return cached.dimensions
  }
  const dimensions: Record<string, number> = {}
  try {
    const names = [...DIMENSION_KEYS]
    const reply = await agentGeometryInspectV1(geometryId, encodePacket([
      'none', '', '', '0', '1', '0', '', String(names.length), ...names, '0',
    ])) as InspectionReply
    if (reply && reply.ok !== false && (!reply.modelEpoch || reply.modelEpoch === epoch)) {
      for (const parameter of reply.parameters ?? []) {
        if (typeof parameter.name === 'string' && DIMENSION_KEYS.has(parameter.name) &&
            typeof parameter.value === 'number' && Number.isFinite(parameter.value) &&
            dimensions[parameter.name] === undefined) {
          dimensions[parameter.name] = parameter.value
        }
      }
    }
  } catch {
    /* Context enrichment is optional; native tools remain authoritative. */
  }
  if (generation === cacheGeneration && Object.keys(dimensions).length) cacheSet(key, { revision, epoch, dimensions })
  return dimensions
}

interface UiSelection {
  id: string
  name: string
  type: string
  dimensions?: Record<string, number>
}

type SetSummary = { index: number; name: string; member_count: number }
type OperatingPoint = { alpha: number; beta: number; mach: number; ld?: number }
type ViewerSummary = { name: string; current?: OperatingPoint; best?: OperatingPoint }

function activeResults(): ViewerSummary | undefined {
  const { open, name, adb, cases, polar, caseIndex } = useViewer.getState()
  if (!open || !adb) return undefined
  const point = (index: number): OperatingPoint | undefined => {
    const row = cases[index]
    let condition = row
    if (!condition) {
      try {
        const native = adb.getCase(index)
        condition = { alpha: native.alpha, beta: native.beta, mach: native.mach, comment: '' }
      } catch { return undefined }
    }
    const { alpha, beta, mach } = condition
    if (![alpha, beta, mach].every(Number.isFinite)) return undefined
    const ld = polar ? polarRow(polar, mach, alpha, beta)?.['L/D'] : undefined
    return { alpha, beta, mach, ...(typeof ld === 'number' && Number.isFinite(ld) ? { ld } : {}) }
  }
  return { name: boundedString(name, 160), current: point(caseIndex),
    ...(polar && cases.length ? { best: point(bestLdCase(cases, polar)) } : {}) }
}

export interface WireBlueprintSummary {
  active: boolean
  views: string[]
  length_unit?: 'm' | 'ft' | 'native'
  consistency_ok?: boolean
}

export interface UiContext {
  file_name?: string
  selected_geometries: UiSelection[]
  active_candidate_ref?: string
  workspace_path?: string
  dirty?: boolean
  named_sets?: SetSummary[]
  active_results?: ViewerSummary
  manual_edit_diff?: WireManualEditDiff
  pinned_parms?: WirePinnedParm[]
  active_view?: ActiveViewSnapshot
  blueprints?: WireBlueprintSummary
}

const UI_CONTEXT_LIMIT = 2800

export function primaryGeometryId({ tree, selectedId }: Pick<ReturnType<typeof useStore.getState>, 'tree' | 'selectedId'>) {
  if (!tree?.active.length) return selectedId
  return selectedId && tree.active.includes(selectedId) ? selectedId : tree.active[0]
}

const boundedString = (value: string, length: number) => Array.from(value).slice(0, length).join('')

/** Capture at send time. Native tools still resolve and authorize all operations. */
export async function captureBrowserContext(projectId?: string | null): Promise<UiContext | undefined> {
  const state = useStore.getState()
  const { tree, selectedId, valuesRev } = state
  if (!tree) return undefined

  const context: UiContext = { selected_geometries: [], dirty: tree.dirty }
  const association = useModelAssociation.getState()
  const path = tree.rawFileName
  const file = path && path.startsWith('/work/') && path.length <= 512 && !/[\\\0]/.test(path) &&
    path.slice(6).split('/').every(part => part && part !== '.' && part !== '..')
    ? path : undefined
  const associated = file && association.path === file && association.epoch === tree.modelEpoch &&
    association.vehicleId === tree.vehicleId && association.status === 'present'
  // Native File > Open can set the engine filename without going through the Files panel.
  if (file && (associated || await engineStatFile(file).catch(() => null))) context.workspace_path = file
  context.active_results = activeResults()
  const fits = () => utf8ByteLength(JSON.stringify(context)) <= UI_CONTEXT_LIMIT
  const selectedIds = new Set([primaryGeometryId(state), ...tree.active])
  for (const id of selectedIds) {
    if (!id || id.length > 128) continue
    const geom = state.geomsById[id]
    if (!geom) continue
    context.selected_geometries.push({
      id, name: boundedString(geom.name, 160), type: boundedString(geom.type, 80),
    })
    if (!fits()) context.selected_geometries.pop()
    if (context.selected_geometries.length === 8) break
  }
  if (tree.fileName) {
    context.file_name = boundedString(tree.fileName, 160)
    if (!fits()) delete context.file_name
  }
  const { mode, snapshot } = useCandidateView.getState()
  if (mode !== 'current' && snapshot?.candidate_ref) {
    context.active_candidate_ref = snapshot.candidate_ref
    if (!fits()) delete context.active_candidate_ref
  }
  if (
    state.activeView
    && state.activeView.dir.every(Number.isFinite)
    && state.activeView.target.every(Number.isFinite)
  ) {
    const viewName = boundedString(state.activeView.name, 24).trim() || 'custom'
    context.active_view = {
      name: viewName,
      ortho: Boolean(state.activeView.ortho),
      dir: state.activeView.dir,
      target: state.activeView.target,
    }
    if (!fits()) delete context.active_view
  }
  const bpSummary = state.blueprintSummary
  const summaryMatchesProject =
    bpSummary != null && (!projectId || bpSummary.projectId === projectId)
  if (summaryMatchesProject) {
    if (bpSummary.active) {
      context.blueprints = {
        active: true,
        views: bpSummary.views.slice(0, 4),
        ...(bpSummary.length_unit ? { length_unit: bpSummary.length_unit } : {}),
        ...(bpSummary.consistency_ok !== undefined ? { consistency_ok: bpSummary.consistency_ok } : {}),
      }
      if (!fits()) delete context.blueprints
    }
  } else {
    const bg3ds = useMirror.getState().viewState?.bg3d ?? []
    const safePid = projectId ? (projectId.replace(/[^a-zA-Z0-9_-]/g, '').slice(0, 32) || 'proj') : null
    const prefix = safePid ? `/.blueprints/${safePid}_` : '/.blueprints/'
    const managed = bg3ds.filter((b) => typeof b.file === 'string' && b.file.includes(prefix))
    if (managed.length > 0) {
      const views = managed
        .map((b) => (b.file.includes('top_ortho') ? 'top_ortho' : b.file.includes('side_ortho') ? 'side_ortho' : b.file.includes('front_ortho') ? 'front_ortho' : 'ortho'))
        .slice(0, 4)
      context.blueprints = { active: true, views }
      if (!fits()) delete context.blueprints
    }
  }

  const selected = context.selected_geometries[0]
  const [dimensions, sets, manualDiff] = await Promise.all([
    selected ? readGeometryDimensions(selected.id, valuesRev, tree.modelEpoch ?? '') : ({} as Record<string, number>),
    tree.modelEpoch && tree.modelEpochValid !== false
      ? callGuarded<{ revision: number; sets: SetSummary[] }>('agentUiSets', '', '', 0, tree.modelEpoch).catch(() => null)
      : null,
    peekManualEditDiff().catch(() => undefined),
  ])
  const current = useStore.getState()
  // Only discard the entire context if the model epoch itself changed (different model loaded).
  // A benign rev/valuesRev tick during sendTurn should still preserve manual_edit_diff & pinned_parms.
  if (!current.tree || current.tree.modelEpoch !== tree.modelEpoch) return undefined
  const dimsAndSetsFresh =
    current.tree === tree && current.selectedId === selectedId && current.valuesRev === valuesRev

  const wireManualDiff = serializeManualEditDiffForWire(manualDiff)
  if (wireManualDiff) {
    context.manual_edit_diff = wireManualDiff
    if (!fits()) delete context.manual_edit_diff
  }

  if (supportsPinnedUiContext()) {
    const wirePinned = serializePinnedParmsForWire(Object.values(useRelayStore.getState().pinned))
    if (wirePinned.length) {
      context.pinned_parms = []
      for (const pin of wirePinned) {
        context.pinned_parms.push(pin)
        if (!fits()) {
          context.pinned_parms.pop()
          break
        }
      }
      if (!context.pinned_parms.length) delete context.pinned_parms
    }
  }

  if (dimsAndSetsFresh) {
    for (const [key, value] of Object.entries(dimensions)) {
      if (!selected) break
      // The backend may serialize integers with a decimal suffix.
      const previous = selected.dimensions
      selected.dimensions = { ...previous, [key]: value }
      const bytes = utf8ByteLength(JSON.stringify(context))
      if (bytes + 4 * Object.keys(selected.dimensions).length > UI_CONTEXT_LIMIT) {
        if (previous) selected.dimensions = previous
        else delete selected.dimensions
      }
    }
    if (sets?.revision === tree.rev) {
      context.named_sets = []
      for (const item of sets.sets.slice(0, 16)) {
        context.named_sets.push({ ...item, name: boundedString(item.name, 80) })
        if (!fits()) context.named_sets.pop()
      }
    }
  }
  return context
}
