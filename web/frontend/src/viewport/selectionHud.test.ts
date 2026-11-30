import { describe, expect, it } from 'vitest'
import { selectionMetrics, symmetryCopies } from './selectionHud'

const l = (_cn: string, en: string) => en

describe('selected geometry HUD', () => {
  it('shows wing span, area and aspect ratio from native readback', () => {
    expect(selectionMetrics('Wing', { TotalSpan: 3, TotalArea: 1.5, TotalAR: 6 }, l)).toEqual([
      { label: 'Span', value: '3.00' },
      { label: 'Area', value: '1.50' },
      { label: 'AR', value: '6.00' },
    ])
  })

  it('uses fuselage dimensions and native symmetry flags without inventing units', () => {
    expect(selectionMetrics('Fuselage', { Length: 1.8, X_Rel_Location: 0.2, Y_Rel_Location: 0, Z_Rel_Location: -0.1 }, l))
      .toEqual([
        { label: 'Length', value: '1.80' },
        { label: 'X', value: '0.20' },
        { label: 'Y / Z', value: '0.00 / -0.10' },
      ])
    expect(symmetryCopies({ Sym_Planar_Flag: 0 })).toBe(1)
    expect(symmetryCopies({ Sym_Planar_Flag: 2 })).toBe(2)
    expect(symmetryCopies({})).toBeUndefined()
  })
})
