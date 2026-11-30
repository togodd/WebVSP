import { beforeEach, expect, test, vi } from 'vitest'
import { api } from '../../api/client'
import { useStore } from '../../store'

vi.mock('../../api/client', () => ({
  api: { geomParmIds: vi.fn(), geomParm: vi.fn() },
}))

import { captureBrowserContext } from './browserContext'

const geom = {
  id: 'wing', name: 'Main wing', type: 'Wing', parent: null, children: [],
  shown: true, drawType: 2, color: [0, 0, 1] as [number, number, number], numXSecSurfs: 1,
}

beforeEach(() => {
  vi.clearAllMocks()
  vi.mocked(api.geomParmIds).mockResolvedValue(['p1', 'p2', 'p3'])
  vi.mocked(api.geomParm).mockImplementation(async (_id: string, parm: string) =>
    parm === 'p1' ? { name: 'TotalSpan', value: 3, group: 'WingGeom' }
      : parm === 'p2' ? { name: 'Twist', value: -2, group: 'XSec_1' }
        : { name: 'TotalArea', value: 1.5, group: 'WingGeom' })
  useStore.setState({
    tree: {
      geoms: [geom], active: ['wing'], vehicleId: 'v', fileName: 'uav.vsp3', version: '3',
      rev: 7, dirty: false, undo: { canUndo: false, canRedo: false, undoLabel: null, redoLabel: null },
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
    dimensions: { TotalSpan: 3, TotalArea: 1.5 },
  })
})
