import { beforeEach, expect, test, vi } from 'vitest'
import { useStore } from '../../store'

vi.mock('../../api/wasmEngine', () => ({
  wasmConnect: vi.fn(),
  wasmRequest: vi.fn(),
  WasmEngineError: class extends Error {},
  agentGeometryInspectV1: vi.fn(),
}))

import { agentGeometryInspectV1 } from '../../api/wasmEngine'
import { captureBrowserContext } from './browserContext'

const geom = {
  id: 'wing', name: 'Main wing', type: 'Wing', parent: null, children: [],
  shown: true, drawType: 2, color: [0, 0, 1] as [number, number, number], numXSecSurfs: 1,
}

beforeEach(() => {
  vi.clearAllMocks()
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
    model_revision: 7, values_revision: 4, geometry_count: 1, length_unit: 'native',
    last_action: 'Set sweep',
  })
  expect(context?.active_selection[0]).toMatchObject({
    id: 'wing', name: 'Main wing', type: 'Wing',
    dimensions: { TotalSpan: 3, TotalArea: 1.5, TotalAR: 6, Sym_Planar_Flag: 2 },
    symmetry_copies: 2,
  })
  expect(agentGeometryInspectV1).toHaveBeenCalledTimes(1)
})

test('does not use a geometry reply from another model epoch', async () => {
  useStore.setState({ valuesRev: 5 })
  vi.mocked(agentGeometryInspectV1).mockResolvedValueOnce({
    ok: true, modelEpoch: '41', parameters: [{ name: 'TotalSpan', value: 99 }],
  })
  const context = await captureBrowserContext()
  expect(context?.active_selection[0]).not.toHaveProperty('dimensions')
})
