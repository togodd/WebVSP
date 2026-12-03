import { useStore } from '../../store'
import { agentGeometryInspectV1 } from '../../api/wasmEngine'
import { useCandidateView } from '../candidateView'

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
export function dimensionCacheSize() { return dimensionCache.size }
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

const encoder = new TextEncoder()
const packet = (fields: string[]) =>
  `${fields.length};${fields.map(field => `${encoder.encode(field).length}:${field}`).join('')}`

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
    const reply = await agentGeometryInspectV1(geometryId, packet([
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

export interface UiContext {
  file_name?: string
  selected_geometries: UiSelection[]
  active_candidate_ref?: string
}

const UI_CONTEXT_LIMIT = 1024

export function primaryGeometryId({ tree, selectedId }: Pick<ReturnType<typeof useStore.getState>, 'tree' | 'selectedId'>) {
  if (!tree?.active.length) return selectedId
  return selectedId && tree.active.includes(selectedId) ? selectedId : tree.active[0]
}

const boundedString = (value: string, length: number) => Array.from(value).slice(0, length).join('')

/** Capture at send time. Native tools still resolve and authorize all operations. */
export async function captureBrowserContext(): Promise<UiContext | undefined> {
  const state = useStore.getState()
  const { tree, selectedId, valuesRev } = state
  if (!tree) return undefined

  const context: UiContext = { selected_geometries: [] }
  const fits = () => encoder.encode(JSON.stringify(context)).length <= UI_CONTEXT_LIMIT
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

  const selected = context.selected_geometries[0]
  if (!selected) return context
  const dimensions = await readGeometryDimensions(selected.id, valuesRev, tree.modelEpoch ?? '')
  const current = useStore.getState()
  if (current.tree !== tree || current.selectedId !== selectedId || current.valuesRev !== valuesRev) return undefined

  for (const [key, value] of Object.entries(dimensions)) {
    // The backend may serialize integers with a decimal suffix.
    const previous = selected.dimensions
    selected.dimensions = { ...previous, [key]: value }
    const bytes = encoder.encode(JSON.stringify(context)).length
    if (bytes + 4 * Object.keys(selected.dimensions).length > UI_CONTEXT_LIMIT) {
      if (previous) selected.dimensions = previous
      else delete selected.dimensions
    }
  }
  return context
}
