import { api } from '../../api/client'
import { useStore } from '../../store'

const DIMENSION_KEYS = new Set([
  'TotalSpan', 'TotalProjectedSpan', 'TotalArea', 'TotalAR', 'TotalChord', 'MAC',
  'Sweep', 'Dihedral', 'Length', 'Diameter', 'NumBlade',
  'X_Rel_Location', 'Y_Rel_Location', 'Z_Rel_Location',
])

const dimensionCache = new Map<string, { revision: number; dimensions: Record<string, number> }>()

async function geometryDimensions(geometryId: string, revision: number) {
  const cached = dimensionCache.get(geometryId)
  if (cached?.revision === revision) return cached.dimensions
  const dimensions: Record<string, number> = {}
  try {
    const ids = await api.geomParmIds(geometryId)
    for (const parm of ids.slice(0, 120)) {
      const item = await api.geomParm(geometryId, parm)
      if (DIMENSION_KEYS.has(item.name) && Number.isFinite(item.value)) dimensions[item.name] = item.value
      if (Object.keys(dimensions).length >= 12) break
    }
  } catch {
    /* Context enrichment is optional; native tools remain authoritative. */
  }
  dimensionCache.set(geometryId, { revision, dimensions })
  return dimensions
}

/** Capture at send time; this is model context, never a write authorization. */
export async function captureBrowserContext() {
  const state = useStore.getState()
  if (!state.tree) return undefined
  const ids = [...new Set([...(state.tree.active ?? []), ...(state.selectedId ? [state.selectedId] : [])])]
  const selectedId = state.selectedId
  const selectedDimensions = selectedId ? await geometryDimensions(selectedId, state.valuesRev) : {}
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
        ...(id === selectedId && Object.keys(selectedDimensions).length ? { dimensions: selectedDimensions } : {}),
      }] : []
    }),
  }
}
