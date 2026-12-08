import { create } from 'zustand'
import { useStore } from '../store'

/** X / Delete: the geoms waiting on "are you sure", and what deleting them does. */
export const useDeleteAsk = create<{ names: string[]; onDelete: (() => void) | null }>(() => ({
  names: [],
  onDelete: null,
}))

/** Asks before deleting the selection; onDelete runs if the answer is yes. */
export function askDelete(onDelete: () => void, names?: string[]) {
  const { tree, geomsById } = useStore.getState()
  const targets = names ?? tree?.active.map((id) => geomsById[id]?.name ?? id) ?? []
  if (targets.length) useDeleteAsk.setState({ names: targets, onDelete })
}
