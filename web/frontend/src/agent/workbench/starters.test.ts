import { describe, expect, it } from 'vitest'
import { workbenchStarters } from './starters'

const l = (_cn: string, en: string) => en

describe('contextual workbench starters', () => {
  it('prioritizes idea generation for an empty model', () => {
    expect(workbenchStarters({ geometryCount: 0, l }).map(item => item.id)).toEqual([
      'concept', 'diagnose', 'aero', 'study', 'export',
    ])
  })

  it('prioritizes the selected live part and never sends automatically', () => {
    const starters = workbenchStarters({
      geometryCount: 3, l, selected: { id: 'wing-1', name: 'Main wing', type: 'Wing' },
    })
    expect(starters[0].id).toBe('optimize-selected')
    expect(starters[0].label).toContain('Main wing')
    expect(starters[0].prompt).toContain('wing-1')
    expect(starters[1].id).toBe('diagnose')
  })

  it('puts current-model diagnosis first when no part is selected', () => {
    expect(workbenchStarters({ geometryCount: 1, l })[0].id).toBe('diagnose')
  })
})
