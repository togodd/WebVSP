import { useEffect, useState } from 'react'
import { useStore } from '../../store'
import { primaryGeometryId, readGeometryDimensions } from './browserContext'

export function useSelectedGeometry() {
  const selected = useStore(state => state.geomsById[primaryGeometryId(state) ?? ''] ?? null)
  const valuesRev = useStore(state => state.valuesRev)
  const epoch = useStore(state => state.tree?.modelEpoch ?? '')
  const id = selected?.id
  const [inspection, setInspection] = useState<{
    id: string; valuesRev: number; epoch: string; dimensions: Record<string, number>
  }>()
  useEffect(() => {
    if (!id) return
    let cancelled = false
    void readGeometryDimensions(id, valuesRev, epoch).then((next) => {
      if (!cancelled) setInspection({ id, valuesRev, epoch, dimensions: next })
    })
    return () => { cancelled = true }
  }, [id, valuesRev, epoch])
  const dimensions = inspection && inspection.id === id && inspection.valuesRev === valuesRev && inspection.epoch === epoch
    ? inspection.dimensions : {}
  return { selected, dimensions, valuesRev }
}
