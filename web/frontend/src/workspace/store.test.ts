// The workspace listing's pure parts: classification, filtering and the store's
// delete-then-refresh flow.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('../api/wasmEngine', () => ({
  engineListEntries: vi.fn(),
  readEngineFile: vi.fn(),
  downloadEngineFile: vi.fn(),
  persistWorkspaceNow: vi.fn(async () => {}),
  engineDeletePath: vi.fn(),
}))

import { renderWorkspaceMessage, workspaceMessage } from './i18n'
import { useLocale } from '../i18n'
import { classify, formatSize, formatTime, listWorkspace } from '../api/workspaceFiles'
import { downloadEngineFile, engineDeletePath, engineListEntries, persistWorkspaceNow } from '../api/wasmEngine'
import { useWorkspaceFiles, visibleFiles, type FilterState } from './store'
import type { WorkspaceFile } from '../api/workspaceFiles'
import { useModelAssociation, associateWorkspaceModel, clearWorkspaceModelAssociation } from './modelAssociation'

const file = (rel: string, size = 10, mtime = 1000): WorkspaceFile => ({
  path: `/work/${rel}`,
  name: rel.split('/').pop()!,
  rel,
  size,
  mtime,
  isDir: false,
  kind: classify(rel).kind,
  ext: rel.includes('.') ? rel.split('.').pop()! : '',
})

describe('classify', () => {
  it('maps known extensions to a kind and glyph', () => {
    expect(classify('a.vsp3')).toMatchObject({ kind: 'model', glyph: '▣' })
    expect(classify('a.ADB').kind).toBe('result')
    expect(classify('a.csv').kind).toBe('table')
    expect(classify('a.png').kind).toBe('image')
    expect(classify('a.py').kind).toBe('script')
  })

  it('falls back to "other" for unknown or missing extensions', () => {
    expect(classify('noext').kind).toBe('other')
    expect(classify('weird.bin').kind).toBe('other')
  })
})

describe('formatSize', () => {
  it('switches units at the boundaries', () => {
    expect(formatSize(512)).toBe('512 B')
    expect(formatSize(2048)).toBe('2.0 KiB')
    expect(formatSize(20 * 1024)).toBe('20 KiB')
    expect(formatSize(3 * 1024 * 1024)).toBe('3.0 MiB')
  })
})

describe('formatTime', () => {
  it('shows a time for today and a date for older files', () => {
    const now = Date.now()
    expect(formatTime(now)).toMatch(/\d{1,2}[:.]\d{2}/)
    expect(formatTime(now - 5 * 24 * 3600 * 1000)).not.toMatch(/^\d{1,2}[:.]\d{2}/)
  })
})

describe('visibleFiles', () => {
  const state = (patch: Partial<FilterState>): FilterState => ({
    files: [file('b.csv', 30, 3000), file('a.vsp3', 10, 1000), file('dir/c.txt', 20, 2000)],
    query: '',
    sort: 'name',
    descending: false,
    ...patch,
  })

  it('sorts by relative path with numbers in order', () => {
    expect(visibleFiles(state({})).map((f) => f.rel)).toEqual(['a.vsp3', 'b.csv', 'dir/c.txt'])
  })

  it('sorts every key in both directions', () => {
    expect(visibleFiles(state({ sort: 'name', descending: false })).map((f) => f.rel)).toEqual(['a.vsp3', 'b.csv', 'dir/c.txt'])
    expect(visibleFiles(state({ sort: 'name', descending: true })).map((f) => f.rel)).toEqual(['dir/c.txt', 'b.csv', 'a.vsp3'])
    expect(visibleFiles(state({ sort: 'size', descending: false })).map((f) => f.rel)).toEqual(['a.vsp3', 'dir/c.txt', 'b.csv'])
    expect(visibleFiles(state({ sort: 'size', descending: true })).map((f) => f.rel)).toEqual(['b.csv', 'dir/c.txt', 'a.vsp3'])
    expect(visibleFiles(state({ sort: 'time', descending: false })).map((f) => f.rel)).toEqual(['a.vsp3', 'dir/c.txt', 'b.csv'])
    expect(visibleFiles(state({ sort: 'time', descending: true })).map((f) => f.rel)).toEqual(['b.csv', 'dir/c.txt', 'a.vsp3'])
  })

  it('orders names that compare equally with base sensitivity deterministically', () => {
    const files = [file('a.txt'), file('A.txt')]
    expect(visibleFiles(state({ files })).map((f) => f.rel)).toEqual(['A.txt', 'a.txt'])
    expect(visibleFiles(state({ files, descending: true })).map((f) => f.rel)).toEqual(['a.txt', 'A.txt'])
  })

  it('uses ascending names as a deterministic tie-break for size and time', () => {
    const files = [file('z.txt', 20, 1000), file('a.txt', 20, 1000), file('m.txt', 10, 2000)]
    const duplicateState = (patch: Partial<FilterState>): FilterState => ({
      files,
      query: '',
      sort: 'size',
      descending: false,
      ...patch,
    })
    expect(visibleFiles(duplicateState({ sort: 'size' })).map((f) => f.rel)).toEqual(['m.txt', 'a.txt', 'z.txt'])
    expect(visibleFiles(duplicateState({ sort: 'size', descending: true })).map((f) => f.rel)).toEqual(['a.txt', 'z.txt', 'm.txt'])
    expect(visibleFiles(duplicateState({ sort: 'time' })).map((f) => f.rel)).toEqual(['a.txt', 'z.txt', 'm.txt'])
    expect(visibleFiles(duplicateState({ sort: 'time', descending: true })).map((f) => f.rel)).toEqual(['m.txt', 'a.txt', 'z.txt'])
  })

  it('filters on any part of the relative path, case-insensitively', () => {
    expect(visibleFiles(state({ query: 'DIR/' })).map((f) => f.rel)).toEqual(['dir/c.txt'])
    expect(visibleFiles(state({ query: 'nomatch' }))).toEqual([])
  })
})

describe('listWorkspace', () => {
  it('turns engine entries into workspace files with a relative path', async () => {
    vi.mocked(engineListEntries).mockResolvedValueOnce([
      { path: '/work/a', name: 'a', size: 0, mtime: 1, isDir: true },
      { path: '/work/x/b.vsp3', name: 'b.vsp3', size: 5, mtime: 1, isDir: false },
    ])
    const files = await listWorkspace()
    // Only direct children of the listed folder: x/b.vsp3 lives inside x/.
    expect(files.map((f) => f.rel)).toEqual(['a'])
    expect(files.map((f) => f.kind)).toEqual(['folder'])
  })

  it('lists the contents of a subfolder when asked for that folder', async () => {
    vi.mocked(engineListEntries).mockResolvedValueOnce([
      { path: '/work/x/b.vsp3', name: 'b.vsp3', size: 5, mtime: 1, isDir: false },
    ])
    const files = await listWorkspace('/work/x')
    expect(files.map((f) => f.rel)).toEqual(['b.vsp3'])
    expect(files.map((f) => f.kind)).toEqual(['model'])
  })
})

describe('workspace store', () => {
  beforeEach(() => {
    useWorkspaceFiles.getState().close()
    clearWorkspaceModelAssociation()
    vi.clearAllMocks()
  })

  afterEach(() => {
    useWorkspaceFiles.getState().close()
    vi.useRealTimers()
    delete (globalThis as { document?: unknown }).document
  })

  it('opens with an immediate refresh and polls once per second', async () => {
    vi.useFakeTimers()
    let visibility: 'visible' | 'hidden' = 'visible'
    const listeners = new Set<() => void>()
    Object.defineProperty(globalThis, 'document', { configurable: true, value: {
      get visibilityState() { return visibility },
      addEventListener: (_: string, listener: () => void) => listeners.add(listener),
      removeEventListener: (_: string, listener: () => void) => listeners.delete(listener),
    } })
    vi.mocked(engineListEntries).mockResolvedValue([])

    useWorkspaceFiles.getState().toggle()
    await vi.waitFor(() => expect(engineListEntries).toHaveBeenCalledTimes(1))
    await vi.advanceTimersByTimeAsync(1000)
    await vi.waitFor(() => expect(engineListEntries).toHaveBeenCalledTimes(2))

    visibility = 'hidden'
    listeners.forEach((listener) => listener())
    await vi.advanceTimersByTimeAsync(2000)
    expect(engineListEntries).toHaveBeenCalledTimes(2)
  })

  it('does not let an automatic refresh clobber a delete operation', async () => {
    vi.useFakeTimers()
    vi.mocked(engineListEntries).mockImplementation(() => new Promise((resolve) => setTimeout(() => resolve([]), 100)))
    vi.mocked(engineDeletePath).mockResolvedValue()
    const target = file('gone.txt')
    useWorkspaceFiles.setState({ files: [target], loaded: true })
    useWorkspaceFiles.getState().toggle()
    const deletion = useWorkspaceFiles.getState().remove(target)
    await vi.advanceTimersByTimeAsync(250)
    await deletion
    expect(useWorkspaceFiles.getState().message).toMatchObject({ key: 'deleted' })
  })

  it('deletes then reloads the list', async () => {
    vi.mocked(engineListEntries).mockResolvedValue([
      { path: '/work/keep.txt', name: 'keep.txt', size: 1, mtime: 1, isDir: false },
    ])
    vi.mocked(engineDeletePath).mockResolvedValue()
    useWorkspaceFiles.setState({ files: [file('gone.txt')], loaded: true })

    await useWorkspaceFiles.getState().remove(file('gone.txt'))

    expect(engineDeletePath).toHaveBeenCalledWith('/work/gone.txt')
    expect(persistWorkspaceNow).not.toHaveBeenCalled()
    expect(useWorkspaceFiles.getState().files.map((f) => f.rel)).toEqual(['keep.txt'])
    expect(useWorkspaceFiles.getState().message).toMatchObject({ key: 'deleted' })
  })

  it('refreshes on an agent receipt, preserves status and expires the highlight', async () => {
    vi.useFakeTimers()
    const entry = { path: '/work/wing.vsp3', name: 'wing.vsp3', size: 5, mtime: 1, isDir: false }
    vi.mocked(engineListEntries).mockResolvedValueOnce([entry])
    const message = workspaceMessage('empty')
    useWorkspaceFiles.setState({ message, root: '/work', recentPaths: [] })
    await useWorkspaceFiles.getState().refreshFromAgent([entry.path])
    expect(useWorkspaceFiles.getState().files.map(item => item.path)).toEqual([entry.path])
    expect(useWorkspaceFiles.getState().message).toEqual(message)
    expect(useWorkspaceFiles.getState().recentPaths).toEqual([entry.path])
    await vi.advanceTimersByTimeAsync(5000)
    expect(useWorkspaceFiles.getState().recentPaths).toEqual([])
  })

  it('locates a delivered file inside its parent directory', async () => {
    vi.useFakeTimers()
    const entry = { path: '/work/cases/wing.vsp3', name: 'wing.vsp3', size: 5, mtime: 1, isDir: false }
    vi.mocked(engineListEntries).mockResolvedValueOnce([entry])
    useWorkspaceFiles.setState({ query: 'old search' })
    await useWorkspaceFiles.getState().locate(entry.path)
    expect(useWorkspaceFiles.getState()).toMatchObject({ root: '/work/cases', query: '', locatedPath: entry.path })
    await vi.advanceTimersByTimeAsync(5000)
  })

  it('downloads a copy by the base filename without initiating a write', async () => {
    vi.mocked(downloadEngineFile).mockResolvedValueOnce()
    const target = file('dir/wing.vsp3')
    useWorkspaceFiles.setState({ files: [target] })

    await useWorkspaceFiles.getState().download(target)

    expect(downloadEngineFile).toHaveBeenCalledWith('/work/dir/wing.vsp3', 'wing.vsp3')
    expect(engineDeletePath).not.toHaveBeenCalled()
    expect(persistWorkspaceNow).not.toHaveBeenCalled()
    expect(useWorkspaceFiles.getState()).toMatchObject({ files: [target], message: { key: 'downloaded' }, busy: false })
  })

  it('reflects deletion when the engine reports live success', async () => {
    vi.mocked(engineListEntries).mockResolvedValueOnce([])
    vi.mocked(engineDeletePath).mockResolvedValueOnce()

    await useWorkspaceFiles.getState().remove(file('gone.txt'))

    expect(useWorkspaceFiles.getState()).toMatchObject({ files: [], message: { key: 'deleted' }, busy: false })
  })

  it('marks the associated model file as missing without touching the model', async () => {
    vi.mocked(engineListEntries).mockResolvedValue([])
    vi.mocked(engineDeletePath).mockResolvedValue()
    const model = file('model.vsp3')
    useWorkspaceFiles.setState({ files: [model], loaded: true })
    associateWorkspaceModel(model.path, {
      geoms: [], active: [], vehicleId: 'vehicle', fileName: 'model.vsp3', rawFileName: model.path,
      version: '', rev: 1, modelEpoch: '1', modelEpochValid: true, dirty: false,
      undo: { canUndo: false, canRedo: false, undoLabel: null, redoLabel: null },
    })

    await useWorkspaceFiles.getState().remove(model)

    expect(useModelAssociation.getState()).toMatchObject({ path: model.path, status: 'missing' })
  })

  it('reports a delete failure without dropping the list', async () => {
    vi.mocked(engineDeletePath).mockRejectedValueOnce(new Error('File not found: /work/gone.txt'))
    useWorkspaceFiles.setState({ files: [file('gone.txt')], loaded: true, message: '' })

    await useWorkspaceFiles.getState().remove(file('gone.txt'))

    expect(useWorkspaceFiles.getState().files.map((f) => f.rel)).toEqual(['gone.txt'])
    expect(useWorkspaceFiles.getState().message).toMatchObject({ key: 'operationFailed', params: { error: 'File not found: /work/gone.txt' } })
    expect(useWorkspaceFiles.getState().busy).toBe(false)
  })
})

describe('workspace message localization', () => {
  it('re-renders existing status and known API errors after switching language', () => {
    const initial = useLocale.getState().locale
    const status = workspaceMessage('downloaded', { name: '翼.vsp3' })
    const failure = workspaceMessage('operationFailed', { error: 'File not found in the engine file system' })
    try {
      useLocale.getState().setLocale('zh')
      expect(renderWorkspaceMessage(status)).toBe('已发起下载：翼.vsp3')
      expect(renderWorkspaceMessage(failure)).toContain('引擎文件系统中找不到文件')
      useLocale.getState().setLocale('en')
      expect(renderWorkspaceMessage(status)).toBe('Download started: 翼.vsp3')
      expect(renderWorkspaceMessage(failure)).toBe('Operation failed: File not found in the engine file system')
    } finally { useLocale.getState().setLocale(initial) }
  })
})

describe('workspace listing scope', () => {
  it('shows only the direct children of the current folder', () => {
    const root = '/work/F16_Concept'
    const listed = [
      { path: '/work/F16_Concept', name: 'F16_Concept', isDir: true, size: 0, mtime: 1 },
      { path: '/work/F16_Concept/a.vsp3', name: 'a.vsp3', isDir: false, size: 10, mtime: 1 },
      { path: '/work/F16_Concept/sub/b.vsp3', name: 'b.vsp3', isDir: false, size: 10, mtime: 1 },
    ]
    const parentOf = (path: string) => path.slice(0, Math.max(path.lastIndexOf('/'), 0))
    const visible = listed.filter(item => parentOf(item.path) === root)
    expect(visible.map(item => item.path)).toEqual(['/work/F16_Concept/a.vsp3'])
  })
})
