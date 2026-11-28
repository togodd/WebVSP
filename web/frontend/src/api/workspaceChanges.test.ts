import { describe, expect, it, vi } from 'vitest'
import { FS_ERRNO } from '../dualWasmProbe/sharedFsProtocol'
import { createWorkspaceChanges, type WorkspaceChangeOptions, type WorkspaceChangeOwner } from './workspaceChanges'
import {
  WorkspaceRevisionConflict, workspaceRevision,
  type WorkspaceChangeStorage, type WorkspaceFs, type WorkspacePersistence, type WorkspaceStoredReceipt, type WorkspaceTrashFile,
} from './workspacePersistence'

const DIR = 0o040000
const FILE = 0o100000
const LINK = 0o120000
const owner: WorkspaceChangeOwner = { projectId: 'project', workspaceId: 'workspace', ownerToken: 'owner', ownerRevision: 1, runId: 'run' }
const reconnected = { ...owner, ownerToken: 'new owner', ownerRevision: 2, runId: 'other run' }
const all = { operation: 'trash', scope: { kind: 'all_files' } } as const

function setup(options: WorkspaceChangeOptions = {}) {
  const entries = new Map<string, { mode: number; bytes?: Uint8Array; mtime: number }>([['/work', { mode: DIR, mtime: 0 }]])
  const lstat: WorkspaceFs['stat'] = path => {
    const entry = entries.get(path)
    if (!entry) throw Object.assign(new Error('Missing entry'), { errno: FS_ERRNO.ENOENT })
    return { mode: entry.mode, size: entry.bytes?.length ?? 0, mtime: new Date(entry.mtime) }
  }
  const fs = {
    lstat, stat: lstat,
    readdir: (dir: string) => ['.', '..', ...[...entries.keys()]
      .filter(path => path.slice(0, path.lastIndexOf('/')) === dir)
      .map(path => path.slice(dir.length + 1))],
    mkdirTree(path: string) {
      const components = path.slice(1).split('/')
      let current = ''
      for (const component of components) {
        current += `/${component}`
        if (!entries.has(current)) entries.set(current, { mode: DIR, mtime: 0 })
        if (entries.get(current)!.mode !== DIR) throw new Error('Not a directory')
      }
    },
    readFile: vi.fn((path: string) => entries.get(path)!.bytes!),
    writeFile: vi.fn((path: string, bytes: Uint8Array) => entries.set(path, { mode: FILE, bytes: new Uint8Array(bytes), mtime: 500 })),
    unlink: vi.fn((path: string) => entries.delete(path)),
    utime(path: string, _atime: number, mtime: number) { entries.get(path)!.mtime = mtime },
  }
  const put = (path: string, data: number[], mtime = 20) => {
    fs.mkdirTree(path.slice(0, path.lastIndexOf('/')))
    entries.set(path, { mode: FILE, bytes: new Uint8Array(data), mtime })
  }
  const receipts = new Map<string, WorkspaceStoredReceipt>()
  const trash = new Map<string, WorkspaceTrashFile[]>()
  let revision = 0
  let needsReload = false
  let queue: Promise<unknown> = Promise.resolve()
  const storage: WorkspaceChangeStorage = {
    checkRevision: vi.fn(async () => {}),
    receipt: async id => receipts.get(id),
    trash: async id => trash.get(id) ?? [],
    commit: vi.fn(async (batch, reconcile) => {
      if (batch.files.length) revision++
      const receipt: WorkspaceStoredReceipt = batch.operation === 'trash'
        ? {
          id: batch.id, owner: batch.owner, state: batch.files.length ? 'trashed' : 'no_change',
          remainingCount: batch.remainingCount, trashRemainingCount: batch.remainingCount, fileCount: batch.files.length,
          paths: (batch.files as WorkspaceTrashFile[]).map((file: WorkspaceTrashFile) => file.path), revision, trashRevision: revision,
        }
        : { ...batch.receipt, state: 'restored', remainingCount: batch.remainingCount, revision }
      receipts.set(receipt.id, receipt)
      if (batch.operation === 'restore') trash.delete(receipt.id)
      else trash.set(receipt.id, batch.files)
      try {
        await reconcile(receipt)
        return { receipt, reconciled: true }
      } catch {
        needsReload = true
        return { receipt, reconciled: false }
      }
    }),
  }
  const persistence: WorkspacePersistence = {
    workspaceId: owner.workspaceId,
    get blocked() { return needsReload },
    get needsReload() { return needsReload },
    get revision() { return workspaceRevision(revision) },
    async save() { revision++ },
    async readPersistedFile() { throw new Error('Not part of workspace change storage') },
    withChangeStorage(task) {
      const result = queue.then(() => task(storage))
      queue = result.catch(() => {})
      return result
    },
  }
  const service = createWorkspaceChanges(fs, persistence, options)
  return { service, fs, persistence, storage, entries, put }
}

describe('workspace trash changes', () => {
  it('plans recursively, excludes subtrees, preserves directories and restores only the batch after reconnect', async () => {
    const onReconciled = vi.fn()
    const { service, fs, persistence, storage, entries, put } = setup({ onReconciled })
    put('/work/z', [0])
    put('/work/nested/a', [7, 9], 123)
    put('/work/nested/deep/b', [4])
    put('/work/keep/c', [2])
    fs.mkdirTree('/work/empty')
    entries.set('/work/link', { mode: LINK, mtime: 0 })
    const plan = await service.plan(owner, { ...all, exclude_paths: ['keep', 'z'], expected_revision: service.revision })
    expect(plan).toMatchObject({ operation: 'trash', file_count: 2, total_bytes: 3, sample_paths: ['nested/a', 'nested/deep/b'],
      excluded_count: 2, excluded_paths: ['keep', 'z'] })
    expect(await service.status(owner, plan.plan_id)).toMatchObject({ receipt_state: 'not_committed', remaining_count: 4 })
    expect(fs.unlink).not.toHaveBeenCalled()

    const outcome = await service.apply(owner, plan.plan_id)
    expect(outcome).toMatchObject({
      effect_state: 'committed', persistence: 'committed', removed_count: 2, remaining_count: 2, receipt_state: 'trashed',
      operation_ref: plan.plan_id, receipt_id: plan.plan_id, workspace_revision: 'work_rev_1',
      removed_paths: ['nested/a', 'nested/deep/b'],
    })
    expect([...entries.keys()]).toEqual(['/work', '/work/z', '/work/nested', '/work/nested/deep', '/work/keep', '/work/keep/c', '/work/empty', '/work/link'])
    expect(onReconciled).toHaveBeenCalledWith('trash', ['/work/nested/a', '/work/nested/deep/b'], outcome.receipt_id)
    expect(await service.apply(owner, plan.plan_id)).toEqual(outcome)
    expect(storage.commit).toHaveBeenCalledTimes(1)

    const reopened = createWorkspaceChanges(fs, persistence, { onReconciled })
    expect(await reopened.status(reconnected, outcome.operation_ref)).toEqual(outcome)
    const restoreRef = `restore_${outcome.receipt_id}`
    expect(await reopened.status(reconnected, restoreRef)).toMatchObject({ effect_state: 'no_change', persistence: 'not_committed', receipt_state: 'trashed' })
    const restored = await reopened.restore(reconnected, outcome.receipt_id)
    expect(restored).toMatchObject({
      operation: 'restore', receipt_state: 'restored', restored_count: 2, remaining_count: 4,
      workspace_revision: 'work_rev_2', operation_ref: restoreRef,
    })
    expect(entries.get('/work/nested/a')).toMatchObject({ bytes: Uint8Array.of(7, 9), mtime: 123 })
    expect(onReconciled).toHaveBeenLastCalledWith('restore', ['/work/nested/a', '/work/nested/deep/b'], outcome.receipt_id)
    expect(await reopened.status(reconnected, restored.operation_ref)).toEqual(restored)
    expect(await reopened.restore(reconnected, outcome.receipt_id)).toEqual(restored)
    expect(await reopened.apply(owner, plan.plan_id)).toMatchObject({ removed_count: 2, remaining_count: 2, receipt_state: 'restored', workspace_revision: 'work_rev_1' })
    expect(storage.commit).toHaveBeenCalledTimes(2)
  })

  it('does not remove or restore anything when the workspace was empty', async () => {
    const { service, fs, storage } = setup()
    fs.mkdirTree('/work/nested/empty')
    const plan = await service.plan(owner, all)
    const result = await service.apply(owner, plan.plan_id)
    expect(result).toMatchObject({ effect_state: 'no_change', removed_count: 0, persistence: 'committed', receipt_state: 'no_change', workspace_revision: 'work_rev_0' })
    expect(await service.restore(reconnected, result.receipt_id)).toMatchObject({ effect_state: 'no_change', restored_count: 0 })
    expect(fs.unlink).not.toHaveBeenCalled()
    expect(fs.writeFile).not.toHaveBeenCalled()
    expect(storage.commit).toHaveBeenCalledTimes(1)
  })

  it('rejects each changed owner field on apply and scopes receipt access to the project and workspace', async () => {
    const { service, put } = setup()
    put('/work/a', [1])
    const plan = await service.plan(owner, all)
    const unauthorized = [{ projectId: 'different' }, { ownerToken: 'different' }, { ownerRevision: '1' }, { runId: 'different' }]
    for (const fields of unauthorized) {
      await expect(service.apply({ ...owner, ...fields }, plan.plan_id)).rejects.toMatchObject({ code: 'STALE_PLAN' })
    }
    const result = await service.apply(owner, plan.plan_id)
    for (const fields of unauthorized) {
      await expect(service.apply({ ...owner, ...fields }, plan.plan_id)).rejects.toMatchObject({ code: 'STALE_PLAN' })
    }
    await expect(service.status({ ...owner, projectId: 'different' }, result.operation_ref)).rejects.toMatchObject({ code: 'RECEIPT_NOT_FOUND' })
    await expect(service.restore({ ...owner, projectId: 'different' }, result.receipt_id)).rejects.toMatchObject({ code: 'RECEIPT_NOT_FOUND' })
    await expect(service.restore({ ...owner, workspaceId: 'different' }, result.receipt_id)).rejects.toMatchObject({ code: 'WORKSPACE_MISMATCH' })
  })

  it('rejects expired plans and mismatched revisions', async () => {
    let clock = 10
    const { service, storage, persistence, put } = setup({ now: () => clock, planTtlMs: 100 })
    put('/work/a', [1])
    const old = await service.plan(owner, all)
    expect(old.expires_at).toBe(new Date(110).toISOString())
    clock = 110
    await expect(service.apply(owner, old.plan_id)).rejects.toMatchObject({ code: 'STALE_PLAN' })
    const revised = await service.plan(owner, all)
    await persistence.save()
    await expect(service.apply(owner, revised.plan_id)).rejects.toMatchObject({ code: 'STALE_PLAN' })
    await expect(service.plan(owner, { ...all, expected_revision: 'work_rev_0' })).rejects.toMatchObject({ code: 'STALE_PLAN' })
    expect(storage.commit).not.toHaveBeenCalled()
  })

  it.each(['new target', 'missing target', 'same size and timestamp overwrite'])('detects a changed live manifest (%s)', async change => {
    const { service, fs, storage, entries, put } = setup()
    put('/work/a', [1])
    const plan = await service.plan(owner, all)
    if (change === 'new target') put('/work/b', [1])
    else if (change === 'missing target') entries.delete('/work/a')
    else put('/work/a', [2])
    await expect(service.apply(owner, plan.plan_id)).rejects.toMatchObject({ code: 'STALE_PLAN' })
    expect(storage.commit).not.toHaveBeenCalled()
    expect(fs.unlink).not.toHaveBeenCalled()
  })

  it.each(['../outside', '/work/a', 'nested/../a', 'nested//a', 'link/a', 'link', 'nested'])('rejects invalid or non-file targets (%s)', async path => {
    const { service, fs, entries, put } = setup()
    entries.set('/work/link', { mode: LINK, mtime: 0 })
    put('/work/nested/a', [3])
    await expect(service.plan(owner, { operation: 'trash', scope: { kind: 'paths', paths: [path] } })).rejects.toMatchObject({ code: 'UNSAFE_PATH' })
    expect(fs.readFile).not.toHaveBeenCalled()
  })

  it('bounds samples while reporting the full file and restore conflict counts', async () => {
    const { service, storage, put } = setup()
    const paths = Array.from({ length: 24 }, (_, i) => `file-${String(i).padStart(2, '0')}`)
    for (const path of paths) put(`/work/${path}`, [1])
    const plan = await service.plan(owner, all)
    expect(plan).toMatchObject({ file_count: 24, sample_paths: paths.slice(0, 20) })
    const { receipt_id } = await service.apply(owner, plan.plan_id)
    for (const path of paths) put(`/work/${path}`, [2])
    await expect(service.restore(owner, receipt_id)).resolves.toMatchObject({
      remaining_count: 24, conflict_count: 24, conflicts: paths.slice(0, 20), restored_count: 0,
    })
    expect(storage.commit).toHaveBeenCalledTimes(1)
  })

  it('applies overlapping calls once and deduplicates explicit paths', async () => {
    const { service, storage, put } = setup()
    put('/work/a', [1])
    put('/work/b', [2])
    const plan = await service.plan(owner, { operation: 'trash', scope: { kind: 'paths', paths: ['a', 'a'] } })
    expect(plan).toMatchObject({ file_count: 1, sample_paths: ['a'] })
    const results = await Promise.all([service.apply(owner, plan.plan_id), service.apply(owner, plan.plan_id)])
    expect(results[0]).toEqual(results[1])
    expect(results[0]).toMatchObject({ removed_count: 1, remaining_count: 1 })
    expect(storage.commit).toHaveBeenCalledTimes(1)
  })

  it('keeps the entire trash batch if a restore destination collides or crosses a symlink', async () => {
    const { service, fs, storage, entries, put } = setup()
    put('/work/a', [1])
    put('/work/nested/b', [2])
    const plan = await service.plan(owner, all)
    const result = await service.apply(owner, plan.plan_id)
    put('/work/a', [3])
    entries.set('/work/nested', { mode: LINK, mtime: 0 })
    const conflicts = await service.restore(reconnected, result.receipt_id)
    expect(conflicts).toMatchObject({ ok: false, code: 'RESTORE_CONFLICT', persistence: 'not_committed',
      restored_count: 0, conflicts: ['a', 'nested/b'], conflict_count: 2, receipt_state: 'trashed' })
    expect(fs.writeFile).not.toHaveBeenCalled()
    expect(storage.commit).toHaveBeenCalledTimes(1)
    expect(entries.get('/work/a')!.bytes).toEqual(Uint8Array.of(3))
    entries.delete('/work/a')
    entries.delete('/work/nested')
    expect(await service.restore(reconnected, result.receipt_id)).toMatchObject({ receipt_state: 'restored', restored_count: 2 })
    expect(entries.get('/work/nested/b')!.bytes).toEqual(Uint8Array.of(2))
  })

  it('leaves live files untouched if the durable commit rejects', async () => {
    const { service, fs, storage, put } = setup()
    put('/work/a', [1])
    const plan = await service.plan(owner, all)
    vi.mocked(storage.commit).mockRejectedValueOnce(new WorkspaceRevisionConflict())
    await expect(service.apply(owner, plan.plan_id)).rejects.toMatchObject({ code: 'STALE_PLAN', operation_ref: plan.plan_id })
    expect(await service.status(owner, plan.plan_id)).toMatchObject({ receipt_state: 'not_committed', remaining_count: 1 })
    vi.mocked(storage.commit).mockRejectedValueOnce(new Error('quota'))
    await expect(service.apply(owner, plan.plan_id)).rejects.toMatchObject({ code: 'PERSISTENCE_FAILED' })
    expect(fs.unlink).not.toHaveBeenCalled()
  })

  it('returns a durable receipt and locks further mutations after live reconciliation fails', async () => {
    const { service, fs, put } = setup()
    put('/work/a', [1])
    const plan = await service.plan(owner, all)
    fs.unlink.mockImplementationOnce(() => { throw new Error('unlink failed') })
    const result = await service.apply(owner, plan.plan_id)
    expect(result).toMatchObject({ effect_state: 'unknown', persistence: 'needs_reload', receipt_state: 'trashed' })
    expect(await service.status(reconnected, result.operation_ref)).toEqual(result)
    await expect(service.restore(reconnected, result.receipt_id)).rejects.toMatchObject({ code: 'PERSISTENCE_UNAVAILABLE' })
  })
})
