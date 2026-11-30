import { describe, expect, it, vi } from 'vitest'
import { configureControlMixing } from './controlMixing'
import type { ModelQueries } from './model'

function fixture(copies = 2) {
  const values = new Map<string, number>()
  const rows = Array.from({ length: copies }, (_, i) => ({ id: `p${i}`, name: `Surf_control_${i}_Gain` }))
  const model = {
    api: vi.fn(async () => ['group', 'unrelated']),
    containerParms: vi.fn(async (id: string) => id === 'group' ? rows : [{ id: 'other', name: 'Surf_other_0_Gain' }]),
    call: vi.fn(async (_: string, id: string, __: string, value: number) => values.set(id, value)),
    getParm: vi.fn(async (id: string) => ({ value: values.get(id) })),
  }
  return { model: model as unknown as ModelQueries, values }
}
describe('native control mixing', () => {
  it('sets mirrored pitch gains without changing unrelated controls', async () => {
    const { model, values } = fixture()
    const receipt = await configureControlMixing(model, 'control', 'symmetric')
    expect([...values.values()]).toEqual([1, -1])
    expect(receipt).toHaveLength(1)
    expect(values.has('other')).toBe(false)
  })
  it('uses equal hinge gains for roll and verifies explicit custom gains', async () => {
    const { model, values } = fixture()
    await configureControlMixing(model, 'control', 'antisymmetric')
    expect([...values.values()]).toEqual([1, 1])
    await configureControlMixing(model, 'control', 'custom', [.5, -.3])
    expect([...values.values()]).toEqual([.5, -.3])
  })
  it('requires explicit gains for additional symmetry planes', async () => {
    const { model, values } = fixture(4)
    await expect(configureControlMixing(model, 'control', 'symmetric')).rejects.toThrow('Multi-plane')
    await expect(configureControlMixing(model, 'control', 'custom', [1])).rejects.toThrow('every native')
    expect(values.size).toBe(0)
  })
})
