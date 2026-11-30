import { useEffect, useState } from 'react'
import { useStore } from '../../store'
import { readGeometryDimensions } from './browserContext'

export function useSelectedGeometry() {
  const selected = useStore(state => state.tree?.geoms.find(geom => geom.id === state.selectedId) ?? null)
  const valuesRev = useStore(state => state.valuesRev)
  const epoch = useStore(state => state.tree?.modelEpoch ?? '')
  const [dimensions, setDimensions] = useState<Record<string, number>>({})
  useEffect(() => {
    if (!selected) return
    let cancelled = false
    void readGeometryDimensions(selected.id, valuesRev, epoch).then((next) => {
      if (!cancelled) setDimensions(next)
    })
    return () => { cancelled = true }
  }, [selected?.id, valuesRev, epoch])
  return { selected, dimensions, valuesRev }
}
