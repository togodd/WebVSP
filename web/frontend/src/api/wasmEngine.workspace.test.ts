import { afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { FS_ERRNO } from '../dualWasmProbe/sharedFsProtocol'
import { usePartialImportNotice } from './partialImportNotice'

const DIR = 0o040000
const FILE = 0o100000
const LINK = 0o120000

class ErrnoError extends Error {
  readonly errno: number
  constructor(errno: number) {
    super(`FS errno ${errno}`)
    this.errno = errno
  }
}

function makeFs() {
  const dirs = new Set(['/work'])
  const files = new Map<string, Uint8Array>()
  const links = new Set<string>()
  const exists = (path: string) => dirs.has(path) || files.has(path) || links.has(path)
  const lstat = vi.fn((path: string) => {
    if (!exists(path)) throw new ErrnoError(FS_ERRNO.ENOENT)
    return { mode: dirs.has(path) ? DIR : links.has(path) ? LINK : FILE, size: files.get(path)?.length ?? 0, mtime: new Date(0) }
  })
  const write = (path: string, data: Uint8Array) => { files.set(path, data) }
  const FS = {
    ErrnoError,
    analyzePath: (path: string) => ({ exists: dirs.has(path) || files.has(path) }),
    readdir: (path: string) => ['.', '..', ...[...dirs, ...files.keys(), ...links]
      .filter(item => item.slice(0, item.lastIndexOf('/')) === path)
      .map(item => item.slice(path.length + 1))],
    mkdirTree: vi.fn((path: string) => { dirs.add(path) }),
    stat: lstat,
    lstat,
    isFile: (mode: number) => mode === FILE,
    readFile: vi.fn((path: string) => files.get(path)!),
    writeFile: vi.fn(write),
    unlink: vi.fn((path: string) => { files.delete(path) }),
  }
  return { FS, dirs, files, links, write }
}

let engine: typeof import('./wasmEngine')
let fixture: ReturnType<typeof makeFs>

beforeAll(async () => {
  vi.stubGlobal('window', {})
  try { engine = await import('./wasmEngine') } finally { vi.unstubAllGlobals() }
})
beforeEach(() => {
  fixture = makeFs()
  // The page caches the loaded module. Supply only its filesystem, without a browser or WASM boot.
  vi.stubGlobal('__webvspEnginePromise', Promise.resolve({ FS: fixture.FS }))
  usePartialImportNotice.setState({ notices: [] })
})
afterEach(() => vi.unstubAllGlobals())

const file = (name: string, byte: number) => new File([Uint8Array.of(byte)], name)

describe('workspace uploads', () => {
  it('writes a collision-free batch under /work', async () => {
    await expect(engine.uploadWorkspaceFiles([file('model.vsp3', 1), file('mesh.stl', 2)])).resolves.toEqual([
      '/work/model.vsp3', '/work/mesh.stl',
    ])
    expect([...fixture.files]).toEqual([
      ['/work/model.vsp3', Uint8Array.of(1)], ['/work/mesh.stl', Uint8Array.of(2)],
    ])
  })

  it('keeps a colliding batch together without replacing existing files or links', async () => {
    fixture.write('/work/model.vsp3', Uint8Array.of(1))
    fixture.links.add('/work/upload 2')
    await expect(engine.uploadWorkspaceFiles([file('model.vsp3', 2), file('mesh.stl', 3)])).resolves.toEqual([
      '/work/upload 3/model.vsp3', '/work/upload 3/mesh.stl',
    ])
    expect([...fixture.files]).toEqual([
      ['/work/model.vsp3', Uint8Array.of(1)],
      ['/work/upload 3/model.vsp3', Uint8Array.of(2)],
      ['/work/upload 3/mesh.stl', Uint8Array.of(3)],
    ])
  })

  it('does not write anything if a file fails to stage', async () => {
    const broken = file('mesh.stl', 0)
    const error = new Error('file read failed')
    vi.spyOn(broken, 'arrayBuffer').mockRejectedValue(error)
    await expect(engine.uploadWorkspaceFiles([file('model.vsp3', 1), broken])).rejects.toBe(error)
    expect(fixture.FS.mkdirTree).not.toHaveBeenCalled()
    expect(fixture.FS.writeFile).not.toHaveBeenCalled()
    expect(usePartialImportNotice.getState().notices).toEqual([])
  })

  it.each([false, true])('rolls back a partial write and warns if cleanup fails (%s)', async cleanupFails => {
    const error = new Error('filesystem write failed')
    fixture.FS.writeFile.mockImplementationOnce(fixture.write).mockImplementationOnce((path, data) => {
      fixture.write(path, data)
      throw error
    })
    if (cleanupFails) fixture.FS.unlink.mockImplementationOnce(() => { throw new Error('unlink failed') })

    await expect(engine.uploadWorkspaceFiles([file('model.vsp3', 1), file('mesh.stl', 2)])).rejects.toBe(error)
    expect(fixture.files.has('/work/mesh.stl')).toBe(false)
    expect(fixture.files.has('/work/model.vsp3')).toBe(cleanupFails)
    expect(usePartialImportNotice.getState().notices).toHaveLength(Number(cleanupFails))
  })
})

describe('workspace file dialog paths', () => {
  it('opens existing regular files and allows a new save name in an existing directory', async () => {
    fixture.dirs.add('/work/models')
    fixture.write('/work/models/current.vsp3', Uint8Array.of(1))
    await expect(engine.resolveWorkspaceDialogPath('models/current.vsp3', false)).resolves.toBe('/work/models/current.vsp3')
    await expect(engine.resolveWorkspaceDialogPath('/work/models/new.vsp3', true)).resolves.toBe('/work/models/new.vsp3')
    await expect(engine.resolveWorkspaceDialogPath('models/new.vsp3', false)).rejects.toMatchObject({ errno: FS_ERRNO.ENOENT })
    await expect(engine.resolveWorkspaceDialogPath('missing/new.vsp3', true)).rejects.toMatchObject({ errno: FS_ERRNO.ENOENT })
    await expect(engine.resolveWorkspaceDialogPath('models', true)).rejects.toThrow('Expected a regular file')
  })

  it.each(['/tmp/model.vsp3', '../model.vsp3', '/work/other/../model.vsp3', '/work'])('rejects paths outside the workspace file tree (%s)', async path => {
    await expect(engine.resolveWorkspaceDialogPath(path, true)).rejects.toThrow('inside /work')
    expect(fixture.FS.lstat).not.toHaveBeenCalled()
  })

  it('does not use a symlink as a file or parent directory', async () => {
    fixture.links.add('/work/link')
    await expect(engine.resolveWorkspaceDialogPath('link', false)).rejects.toMatchObject({ errno: FS_ERRNO.ELOOP })
    await expect(engine.resolveWorkspaceDialogPath('link/save.vsp3', true)).rejects.toMatchObject({ errno: FS_ERRNO.ELOOP })
  })

  it('extracts file extensions from native chooser filters', () => {
    expect(engine.filterExts('Model (*.vsp3) or airfoil (*.{af,dat})')).toEqual(['vsp3', 'af', 'dat'])
    expect(engine.filterExts('*.*')).toEqual([])
  })
})
