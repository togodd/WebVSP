import { describe, expect, it } from 'vitest'
import { workbenchStarters } from './starters'

const l = (_cn: string, en: string) => en

describe('contextual workbench starters', () => {
  it('prioritizes idea generation for an empty model', () => {
    expect(workbenchStarters({ geometryCount: 0, l }).map(item => item.id)).toEqual([
      'concept', 'tailless', 'supersonic', 'evtol', 'redesign',
    ])
  })

  it('prioritizes the selected live part and never sends automatically', () => {
    const starters = workbenchStarters({
      geometryCount: 3, l, selected: { id: 'wing-1', name: 'Main wing', type: 'Wing' },
    })
    expect(starters[0].id).toBe('optimize-selected')
    expect(starters[0].label).toBe('Optimize selected part')
    expect(starters[0].prompt).toContain('wing-1')
    expect(starters).toHaveLength(5)
    expect(starters[0].prompt).toMatch(/mass and aerodynamics/)
  })

  it('puts redesign first for an open model and localizes all five scenarios', () => {
    const starters = workbenchStarters({ geometryCount: 1, l: cn => cn })
    expect(starters.map(item => item.id)).toEqual(['redesign', 'concept', 'tailless', 'supersonic', 'evtol'])
    expect(starters.every(item => /[\u3400-\u9fff]/.test(item.label) && /[\u3400-\u9fff]/.test(item.prompt))).toBe(true)
  })
})
