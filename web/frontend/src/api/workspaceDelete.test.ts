import { describe, it, expect, vi } from 'vitest'
import { deleteWorkspacePath } from './workspaceDelete'

describe('workspace deletion durability', () => {
  it('keeps live success and saves once when the first checkpoint fails', async () => {
    const entries = new Map([['/work', 0o040000], ['/work/gone.txt', 0o100000]])
    const stat = (path: string) => {
      if (!entries.has(path)) throw new Error('missing')
      return { mode: entries.get(path)!, size: 0, mtime: new Date(0) }
    }
    const fs = {
      stat, lstat: stat, analyzePath: (path: string) => ({ exists: entries.has(path) }),
      isFile: (mode: number) => mode === 0o100000, readdir: () => [],
      unlink: (path: string) => { entries.delete(path) }, rmdir: vi.fn(),
      mkdirTree: vi.fn(), readFile: () => new Uint8Array(), writeFile: vi.fn(),
    }
    const save = vi.fn().mockRejectedValue(new Error('Quota exceeded'))
    await expect(deleteWorkspacePath(fs, '/work/gone.txt', save)).resolves.toBeUndefined()
    expect(entries.has('/work/gone.txt')).toBe(false)
    expect(save).toHaveBeenCalledTimes(1)
    await expect(deleteWorkspacePath(fs, '/work/gone.txt', save)).rejects.toThrow()
    expect(save).toHaveBeenCalledTimes(1)
  })
})
