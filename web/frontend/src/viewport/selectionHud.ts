export type SelectionMetric = {
  label: string
  value: string
  qualifier?: string
}

export function selectionMetrics(
  type: string,
  dimensions: Record<string, number>,
  l: (chinese: string, english: string) => string,
): SelectionMetric[] {
  const value = (key: string, digits = 3) => {
    const number = dimensions[key]
    return typeof number === 'number' && Number.isFinite(number) ? number.toFixed(digits) : '—'
  }
  const normalized = type.toLowerCase()
  if (normalized === 'wing') return [
    { label: l('翼展', 'Span'), value: value('TotalSpan', 2) },
    { label: l('面积', 'Area'), value: value('TotalArea', 2) },
    { label: 'AR', value: value('TotalAR', 2) },
  ]
  if (normalized === 'propeller' || normalized === 'prop') return [
    { label: l('直径', 'Diameter'), value: value('Diameter', 3) },
    { label: l('叶片', 'Blades'), value: value('NumBlade', 0) },
    { label: 'X', value: value('X_Rel_Location', 2) },
  ]
  if (normalized === 'fuselage' || normalized === 'pod') return [
    { label: l('长度', 'Length'), value: value('Length', 2) },
    { label: 'X', value: value('X_Rel_Location', 2) },
    { label: 'Y / Z', value: `${value('Y_Rel_Location', 2)} / ${value('Z_Rel_Location', 2)}` },
  ]
  return [
    { label: l('长度', 'Length'), value: value('Length', 2) },
    { label: 'X', value: value('X_Rel_Location', 2) },
    { label: 'Z', value: value('Z_Rel_Location', 2) },
  ]
}

export function symmetryCopies(dimensions: Record<string, number>) {
  const flag = dimensions.Sym_Planar_Flag
  if (typeof flag !== 'number' || !Number.isFinite(flag)) return undefined
  return flag === 0 ? 1 : 2
}
