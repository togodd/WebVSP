import { useEffect, useMemo, useState } from 'react'
import { api } from '../api/client'
import { useStore } from '../store'

export interface GridPlace {
  center: [number, number]
  size: number
}

/** Where the ground grid goes: under the whole model's footprint (hidden geoms too, so hiding
 *  some doesn't shrink or move it), square on its longest side in plan. Read again whenever the
 *  model changes (not only when the view is fitted). */
export function useGridPlace(): GridPlace {
  const bounds = useStore((s) => s.bounds)
  const valuesRev = useStore((s) => s.valuesRev)
  const [gridKey, setGridKey] = useState('')
  useEffect(() => {
    let stale = false
    const t = window.setTimeout(() => {
      api.bboxAll().then(
        (b) => !stale && setGridKey(b ? JSON.stringify(b) : ''),
        () => undefined,
      )
    }, 150)
    return () => {
      stale = true
      window.clearTimeout(t)
    }
  }, [valuesRev])
  return useMemo(() => {
    const b = gridKey
      ? (JSON.parse(gridKey) as { min: [number, number, number]; max: [number, number, number] })
      : bounds
        ? {
            min: bounds.center.map((c, k) => c - bounds.size[k] / 2) as [number, number, number],
            max: bounds.center.map((c, k) => c + bounds.size[k] / 2) as [number, number, number],
          }
        : { min: [-10, -10, 0] as [number, number, number], max: [10, 10, 0] as [number, number, number] }
    const center: [number, number] = [(b.min[0] + b.max[0]) / 2, (b.min[1] + b.max[1]) / 2]
    return { center, size: Math.max(b.max[0] - b.min[0], b.max[1] - b.min[1]) }
  }, [gridKey, bounds])
}
