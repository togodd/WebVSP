import { useStore } from '../../store'

/** Capture at send time; this is model context, never a write authorization. */
export function captureBrowserContext() {
  const state = useStore.getState()
  if (!state.tree) return undefined
  const ids = [...new Set([...(state.tree.active ?? []), ...(state.selectedId ? [state.selectedId] : [])])]
  return {
    model_revision: state.tree.rev,
    model_epoch: state.tree.modelEpoch?.slice(0, 128),
    values_revision: state.valuesRev,
    last_action: state.lastAction?.slice(0, 240),
    active_selection: ids.slice(0, 16).flatMap(id => {
      const geom = state.geomsById[id]
      return geom ? [{ id: geom.id.slice(0, 128), name: geom.name.slice(0, 160), type: geom.type.slice(0, 80) }] : []
    }),
  }
}
