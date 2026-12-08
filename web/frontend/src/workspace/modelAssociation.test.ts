import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { ModelTree } from '../api/types'
import {
  clearWorkspaceModelAssociation,
  computeRenamedAssociationPath,
  reconcileModelAssociation,
  renameWorkspaceModelAssociation,
  useModelAssociation,
} from './modelAssociation'

const mocks = vi.hoisted(() => ({
  engineRenamePath: vi.fn(async (_from: string, to: string) => to),
  engineMakeDir: vi.fn(async (p: string) => p),
  setEngineModelFileName: vi.fn(async (_path: string) => {}),
  listWorkspace: vi.fn(async () => []),
}))

vi.mock('../api/wasmEngine', () => ({
  engineRenamePath: mocks.engineRenamePath,
  engineMakeDir: mocks.engineMakeDir,
  setEngineModelFileName: mocks.setEngineModelFileName,
}))

vi.mock('../api/workspaceFiles', () => ({
  WORKSPACE_ROOT: '/work',
  listWorkspace: mocks.listWorkspace,
  deleteWorkspaceFile: vi.fn(async () => {}),
  downloadWorkspaceFile: vi.fn(async () => {}),
}))

import { useWorkspaceFiles } from './store'

function makeTree(rawFileName: string): ModelTree {
  return {
    rev: 1,
    fileName: rawFileName.split('/').pop() ?? rawFileName,
    rawFileName,
    vehicleId: 'veh1',
    modelEpoch: 'ep1',
    modelEpochValid: true,
    selected: [],
    geoms: [],
  } as unknown as ModelTree
}

describe('workspace rename & modelAssociation', () => {
  beforeEach(() => {
    clearWorkspaceModelAssociation()
    vi.clearAllMocks()
  })

  it('updates exact associated model path on direct file rename and survives reconcile', () => {
    useModelAssociation.setState({ path: '/work/uav.vsp3', status: 'present', epoch: 'ep1', vehicleId: 'veh1' })
    renameWorkspaceModelAssociation('/work/uav.vsp3', '/work/uav_v2.vsp3')
    expect(useModelAssociation.getState().path).toBe('/work/uav_v2.vsp3')
    expect(useModelAssociation.getState().status).toBe('present')

    reconcileModelAssociation(makeTree('/work/uav_v2.vsp3'))
    expect(useModelAssociation.getState().path).toBe('/work/uav_v2.vsp3')
    expect(useModelAssociation.getState().status).toBe('present')
  })

  it('updates associated model path when an ancestor directory is renamed without matching sibling prefixes', () => {
    useModelAssociation.setState({ path: '/work/sub/uav.vsp3', status: 'present', epoch: 'ep1', vehicleId: 'veh1' })
    expect(computeRenamedAssociationPath('/work/su', '/work/other')).toBeNull()
    renameWorkspaceModelAssociation('/work/su', '/work/other')
    expect(useModelAssociation.getState().path).toBe('/work/sub/uav.vsp3')

    renameWorkspaceModelAssociation('/work/sub', '/work/archive')
    expect(useModelAssociation.getState().path).toBe('/work/archive/uav.vsp3')
    expect(useModelAssociation.getState().status).toBe('present')
  })

  it('never resurrects a missing association on direct file or ancestor folder rename', () => {
    useModelAssociation.setState({ path: '/work/sub/uav.vsp3', status: 'missing', epoch: 'ep1', vehicleId: 'veh1' })
    expect(computeRenamedAssociationPath('/work/sub/uav.vsp3', '/work/sub/other.vsp3')).toBeNull()
    renameWorkspaceModelAssociation('/work/sub/uav.vsp3', '/work/sub/other.vsp3')
    expect(useModelAssociation.getState().path).toBe('/work/sub/uav.vsp3')
    expect(useModelAssociation.getState().status).toBe('missing')

    renameWorkspaceModelAssociation('/work/sub', '/work/archive')
    expect(useModelAssociation.getState().path).toBe('/work/sub/uav.vsp3')
    expect(useModelAssociation.getState().status).toBe('missing')
  })

  it('store.rename calls setEngineModelFileName for associated file & ancestor folder renames, but not unrelated or missing ones', async () => {
    const fileEntry = {
      path: '/work/uav.vsp3',
      name: 'uav.vsp3',
      rel: 'uav.vsp3',
      size: 100,
      mtime: 0,
      isDir: false,
      kind: 'model' as const,
      ext: 'vsp3',
    }
    const dirEntry = {
      path: '/work/sub',
      name: 'sub',
      rel: 'sub',
      size: 0,
      mtime: 0,
      isDir: true,
      kind: 'folder' as const,
      ext: '',
    }

    // 1. Direct rename of associated file -> updates engine filename + association
    useModelAssociation.setState({ path: '/work/uav.vsp3', status: 'present', epoch: 'ep1', vehicleId: 'veh1' })
    expect(await useWorkspaceFiles.getState().rename(fileEntry, 'uav_v2.vsp3')).toBe(true)
    expect(mocks.engineRenamePath).toHaveBeenCalledWith('/work/uav.vsp3', '/work/uav_v2.vsp3')
    expect(mocks.setEngineModelFileName).toHaveBeenCalledWith('/work/uav_v2.vsp3')
    expect(useModelAssociation.getState().path).toBe('/work/uav_v2.vsp3')

    // 2. Ancestor directory rename -> updates engine filename + association
    vi.clearAllMocks()
    useModelAssociation.setState({ path: '/work/sub/uav.vsp3', status: 'present', epoch: 'ep1', vehicleId: 'veh1' })
    expect(await useWorkspaceFiles.getState().rename(dirEntry, 'archive')).toBe(true)
    expect(mocks.engineRenamePath).toHaveBeenCalledWith('/work/sub', '/work/archive')
    expect(mocks.setEngineModelFileName).toHaveBeenCalledWith('/work/archive/uav.vsp3')
    expect(useModelAssociation.getState().path).toBe('/work/archive/uav.vsp3')

    // 3. Unrelated file rename -> never calls setEngineModelFileName
    vi.clearAllMocks()
    useModelAssociation.setState({ path: '/work/other.vsp3', status: 'present', epoch: 'ep1', vehicleId: 'veh1' })
    expect(await useWorkspaceFiles.getState().rename(fileEntry, 'uav_v2.vsp3')).toBe(true)
    expect(mocks.setEngineModelFileName).not.toHaveBeenCalled()
    expect(useModelAssociation.getState().path).toBe('/work/other.vsp3')

    // 4. Missing association -> never calls setEngineModelFileName or resurrects status
    vi.clearAllMocks()
    useModelAssociation.setState({ path: '/work/uav.vsp3', status: 'missing', epoch: 'ep1', vehicleId: 'veh1' })
    expect(await useWorkspaceFiles.getState().rename(fileEntry, 'uav_v2.vsp3')).toBe(true)
    expect(mocks.setEngineModelFileName).not.toHaveBeenCalled()
    expect(useModelAssociation.getState().path).toBe('/work/uav.vsp3')
    expect(useModelAssociation.getState().status).toBe('missing')
  })
})
