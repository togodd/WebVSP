import { beforeEach, expect, test, vi } from 'vitest'
import { useStore } from '../../store'

vi.mock('../../api/wasmEngine', () => ({
  wasmConnect: vi.fn(),
  wasmRequest: vi.fn(),
  WasmEngineError: class extends Error {},
  agentGeometryInspectV1: vi.fn(),
  callGuarded: vi.fn().mockResolvedValue({ revision: 7, sets: [] }),
}))

import { agentGeometryInspectV1 } from '../../api/wasmEngine'
import { captureBrowserContext, clearDimensionCache, dimensionCacheSize, MAX_DIMENSION_CACHE, readGeometryDimensions } from './browserContext'

const geom = {
  id: 'wing', name: 'Main wing', type: 'Wing', parent: null, children: [],
  shown: true, drawType: 2, color: [0, 0, 1] as [number, number, number], numXSecSurfs: 1,
}

beforeEach(() => {
  vi.clearAllMocks()
  clearDimensionCache()
  vi.mocked(agentGeometryInspectV1).mockResolvedValue({
    ok: true, modelEpoch: '42',
    parameters: [
      { name: 'TotalSpan', value: 3 },
      { name: 'TotalArea', value: 1.5 },
      { name: 'TotalAR', value: 6 },
      { name: 'Sym_Planar_Flag', value: 2 },
    ],
  })
  useStore.setState({
    tree: {
      geoms: [geom], active: ['wing'], vehicleId: 'v', fileName: 'uav.vsp3', version: '3',
      rev: 7, modelEpoch: '42', dirty: false,
      undo: { canUndo: false, canRedo: false, undoLabel: null, redoLabel: null },
    },
    geomsById: { wing: geom },
    selectedId: 'wing',
    valuesRev: 4,
    lastAction: 'Set sweep',
  })
})

test('captures native dimensions for the selected part without granting writes', async () => {
  const context = await captureBrowserContext()
  expect(context).toMatchObject({
    file_name: 'uav.vsp3',
  })
  expect(context?.selected_geometries[0]).toEqual({
    id: 'wing', name: 'Main wing', type: 'Wing',
    dimensions: { TotalSpan: 3, TotalArea: 1.5, TotalAR: 6, Sym_Planar_Flag: 2 },
  })
  expect(agentGeometryInspectV1).toHaveBeenCalledTimes(1)
})

test('does not use a geometry reply from another model epoch', async () => {
  useStore.setState({ valuesRev: 5 })
  vi.mocked(agentGeometryInspectV1).mockResolvedValueOnce({
    ok: true, modelEpoch: '41', parameters: [{ name: 'TotalSpan', value: 99 }],
  })
  const context = await captureBrowserContext()
  expect(context?.selected_geometries[0]).not.toHaveProperty('dimensions')
})

test('keeps the primary selection first and bounds the selection count and UTF-8 size', async () => {
  const state = useStore.getState()
  const geoms = Array.from({ length: 12 }, (_, index) => ({ ...geom, id: `part-${index}` }))
  const active = geoms.map(item => item.id)
  useStore.setState({
    tree: { ...state.tree!, active, geoms },
    geomsById: Object.fromEntries(geoms.map(item => [item.id, item])),
    selectedId: active[11],
  })
  const context = await captureBrowserContext()
  expect(context?.selected_geometries).toHaveLength(8)
  expect(context?.selected_geometries[0].id).toBe('part-11')

  useStore.setState({
    geomsById: Object.fromEntries(geoms.map(item => [item.id, { ...item, name: '机翼'.repeat(80) }])),
  })
  const bounded = await captureBrowserContext()
  expect(bounded?.selected_geometries[0].id).toBe('part-11')
  expect(new TextEncoder().encode(JSON.stringify(bounded)).length).toBeLessThanOrEqual(2800)
})

test('drops a snapshot when the live selection changes during native readback', async () => {
  useStore.setState({ valuesRev: 20 })
  vi.mocked(agentGeometryInspectV1).mockImplementationOnce(async () => {
    useStore.setState({ selectedId: null })
    return { ok: true, modelEpoch: '42', parameters: [{ name: 'TotalSpan', value: 10 }] }
  })
  expect(await captureBrowserContext()).toBeUndefined()
})

test('prioritizes the native tree selection over an earlier local focus', async () => {
  const tail = { ...geom, id: 'tail', name: 'Tail' }
  useStore.setState({
    selectedId: tail.id,
    geomsById: { wing: geom, tail },
  })
  expect((await captureBrowserContext())?.selected_geometries.map(item => item.id)).toEqual(['wing'])
})


test('evicts the least recent dimension sample and clears old model epochs', async () => {
  for (let i = 0; i < MAX_DIMENSION_CACHE; i++) await readGeometryDimensions(String(i), 1, '42')
  await readGeometryDimensions('0', 1, '42')
  await readGeometryDimensions('overflow', 1, '42')
  expect(dimensionCacheSize()).toBe(MAX_DIMENSION_CACHE)
  vi.clearAllMocks()
  await readGeometryDimensions('0', 1, '42')
  expect(agentGeometryInspectV1).not.toHaveBeenCalled()
  await readGeometryDimensions('1', 1, '42')
  expect(agentGeometryInspectV1).toHaveBeenCalledOnce()
  vi.mocked(agentGeometryInspectV1).mockResolvedValueOnce({
    ok: true, modelEpoch: '43', parameters: [{ name: 'TotalSpan', value: 7 }],
  })
  await readGeometryDimensions('new', 1, '43')
  expect(dimensionCacheSize()).toBe(1)
})

test('a late reply cannot repopulate the previous model cache', async () => {
  const old = { ok: true, modelEpoch: '42', parameters: [{ name: 'TotalSpan', value: 3 }] }
  let finish!: (reply: typeof old) => void
  vi.mocked(agentGeometryInspectV1).mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  const pending = readGeometryDimensions('old', 1, '42')
  vi.mocked(agentGeometryInspectV1).mockResolvedValueOnce({ ...old, modelEpoch: '43' })
  await readGeometryDimensions('new', 1, '43')
  finish(old)
  await pending
  expect(dimensionCacheSize()).toBe(1)
  vi.clearAllMocks()
  await readGeometryDimensions('new', 1, '43')
  expect(agentGeometryInspectV1).not.toHaveBeenCalled()
})
