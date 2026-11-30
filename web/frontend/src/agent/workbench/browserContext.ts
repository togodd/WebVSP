import { useStore } from '../../store'
import { agentGeometryInspectV1 } from '../../api/wasmEngine'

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

type InspectionReply = {
  ok?: boolean
  modelEpoch?: string
  parameters?: Array<{ name?: unknown; value?: unknown }>
}

const encoder = new TextEncoder()
const packet = (fields: string[]) =>
  `${fields.length};${fields.map(field => `${encoder.encode(field).length}:${field}`).join('')}`

export async function readGeometryDimensions(geometryId: string, revision: number, epoch: string) {
  const key = `${epoch}:${revision}:${geometryId}`
  const cached = dimensionCache.get(key)
  if (cached?.revision === revision && cached.epoch === epoch) return cached.dimensions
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
  if (Object.keys(dimensions).length) dimensionCache.set(key, { revision, epoch, dimensions })
  return dimensions
}

/** Capture at send time; this is model context, never a write authorization. */
export async function captureBrowserContext() {
  const state = useStore.getState()
  if (!state.tree) return undefined
  const ids = [...new Set([...(state.tree.active ?? []), ...(state.selectedId ? [state.selectedId] : [])])]
  const selectedId = state.selectedId
  const epoch = state.tree.modelEpoch ?? ''
  const selectedDimensions = selectedId
    ? await readGeometryDimensions(selectedId, state.valuesRev, epoch)
    : {}
  const symmetry = selectedDimensions.Sym_Planar_Flag
  return {
    model_revision: state.tree.rev,
    model_epoch: state.tree.modelEpoch?.slice(0, 128),
    values_revision: state.valuesRev,
    last_action: state.lastAction?.slice(0, 240),
    geometry_count: state.tree.geoms.length,
    length_unit: 'native',
    active_selection: ids.slice(0, 16).flatMap(id => {
      const geom = state.geomsById[id]
      return geom ? [{
        id: geom.id.slice(0, 128),
        name: geom.name.slice(0, 160),
        type: geom.type.slice(0, 80),
        ...(id === selectedId && Object.keys(selectedDimensions).length ? {
          dimensions: selectedDimensions,
          symmetry_copies: symmetry === 0 ? 1 : 2,
        } : {}),
      }] : []
    }),
  }
}
