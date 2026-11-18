import { beforeEach, describe, expect, it, vi } from 'vitest'

const engine = vi.hoisted(() => ({ write: vi.fn() }))
vi.mock('./wasmEngine', () => ({ engineWriteFile: engine.write }))

import { mountTestWorkspace } from './pythonWorkspace'

describe('workspace browser fixtures', () => {
  beforeEach(() => vi.clearAllMocks())

  it('seeds regular workspace files without linking them', async () => {
    const model = new Uint8Array([1])
    const plot = new Uint8Array([2, 3])
    await mountTestWorkspace([{ name: 'model.vsp3', bytes: model }, { name: 'demo/plot.csv', bytes: plot }])
    expect(engine.write.mock.calls).toEqual([['/work/model.vsp3', model], ['/work/demo/plot.csv', plot]])
  })

  it('rejects paths outside /work', async () => {
    await expect(mountTestWorkspace([{ name: '../outside.txt', bytes: new Uint8Array() }])).rejects.toThrow(/inside \/work/)
    expect(engine.write).not.toHaveBeenCalled()
  })
})
