import { FS_ERRNO } from '../dualWasmProbe/sharedFsProtocol'
import {
  WORKSPACE_ROOT, WorkspaceRevisionConflict, workspaceFileStamp, workspaceOpaqueId, workspacePath, workspaceRevision,
  type WorkspaceChangeOwner, type WorkspaceChangeStorage, type WorkspaceFs, type WorkspacePersistence,
  type WorkspaceStoredReceipt, type WorkspaceTrashFile,
} from './workspacePersistence'

export type { WorkspaceChangeOwner } from './workspacePersistence'

type Operation = 'trash' | 'restore'
export interface WorkspaceChangeInput {
  operation: 'trash'
  scope: { kind: 'all_files' } | { kind: 'paths'; paths: string[] }
  exclude_paths?: string[]
  expected_revision?: string
}

export interface WorkspaceChangePlan {
  operation: 'trash'
  plan_id: string
  workspace_id: string
  workspace_revision: string
  file_count: number
  total_bytes: number
  sample_paths: string[]
  excluded_count: number
  excluded_paths: string[]
  expires_at: string
}

export interface WorkspaceChangeResult {
  ok?: false
  code?: 'RESTORE_CONFLICT'
  message?: string
  operation: Operation
  receipt_id: string
  operation_ref: string
  workspace_id: string
  workspace_revision: string
  effect_state: 'committed' | 'no_change' | 'unknown'
  persistence: 'committed' | 'not_committed' | 'needs_reload'
  removed_count: number
  restored_count: number
  remaining_count: number
  conflicts: string[]
  conflict_count: number
  removed_paths?: string[]
  restored_paths?: string[]
  receipt_state: WorkspaceStoredReceipt['state'] | 'not_committed'
}

export interface WorkspaceChanges {
  readonly revision: string
  plan(owner: WorkspaceChangeOwner, input: WorkspaceChangeInput): Promise<WorkspaceChangePlan>
  apply(owner: WorkspaceChangeOwner, planId: string): Promise<WorkspaceChangeResult>
  restore(owner: WorkspaceChangeOwner, receiptId: string): Promise<WorkspaceChangeResult>
  status(owner: WorkspaceChangeOwner, operationRef: string): Promise<WorkspaceChangeResult>
}

export interface WorkspaceChangeOptions {
  now?: () => number
  planTtlMs?: number
  onReconciled?: (operation: Operation, paths: readonly string[], receiptId: string) => void | Promise<void>
}

type ErrorCode = 'INVALID_ARGUMENT' | 'UNSAFE_PATH' | 'STALE_PLAN' | 'WORKSPACE_MISMATCH'
  | 'PERSISTENCE_UNAVAILABLE' | 'PERSISTENCE_FAILED' | 'RECEIPT_NOT_FOUND'

export class WorkspaceChangeError extends Error {
  readonly code: ErrorCode
  readonly operation_ref?: string
  constructor(code: ErrorCode, message: string, operationRef?: string) {
    super(message)
    this.name = 'WorkspaceChangeError'
    this.code = code
    this.operation_ref = operationRef
  }
}

const TYPE = 0o170000, FILE = 0o100000, DIR = 0o040000
const MAX_INPUT_PATHS = 1_000
const MAX_PATH_LENGTH = 4_096
const MAX_PLANS = 16
const MAX_PLAN_FILES = 10_000
const MAX_SAMPLE_PATHS = 20
const PLAN_TTL_MS = 5 * 60_000
const RESTORE_PREFIX = 'restore_'

type ChangeFs = WorkspaceFs & { unlink(path: string): void }
type EntryStat = ReturnType<WorkspaceFs['stat']>
interface Scope { paths?: string[]; exclusions: Set<string> }
interface ManifestFile { path: string; stamp: string; size: number; digest: string }
interface Plan {
  owner: WorkspaceChangeOwner
  scope: Scope
  manifest: ManifestFile[]
  revision: string
  expiresAt: number
}

const relative = (path: string) => path.slice(WORKSPACE_ROOT.length + 1)
const parent = (path: string) => path.slice(0, path.lastIndexOf('/'))
const typeOf = (st?: EntryStat) => (st?.mode ?? 0) & TYPE
const sameWorkspace = (a: WorkspaceChangeOwner, b: WorkspaceChangeOwner) =>
  a.projectId === b.projectId && a.workspaceId === b.workspaceId
const sameOwner = (a: WorkspaceChangeOwner, b: WorkspaceChangeOwner) =>
  sameWorkspace(a, b) && a.ownerToken === b.ownerToken && a.ownerRevision === b.ownerRevision && a.runId === b.runId
const notFound = () => new WorkspaceChangeError('RECEIPT_NOT_FOUND', 'No workspace receipt was found for this reference.')
const stale = (operationRef?: string) =>
  new WorkspaceChangeError('STALE_PLAN', 'The workspace plan is unavailable or stale. Review the current workspace and create a new plan.', operationRef)
const unsafePath = () => new WorkspaceChangeError('UNSAFE_PATH', 'Expected a regular workspace file with no symbolic links in its path.')

function inputPaths(paths: unknown): string[] {
  if (!Array.isArray(paths) || paths.length > MAX_INPUT_PATHS) {
    throw new WorkspaceChangeError('INVALID_ARGUMENT', `Expected at most ${MAX_INPUT_PATHS} relative workspace paths.`)
  }
  const canonical = new Set<string>()
  for (const path of paths) {
    if (typeof path !== 'string' || path.startsWith('/') || path.length > MAX_PATH_LENGTH) throw unsafePath()
    try { canonical.add(workspacePath(path)) } catch { throw unsafePath() }
  }
  return [...canonical].sort()
}

function inputScope(input: WorkspaceChangeInput): Scope {
  if (input?.operation !== 'trash' || !['all_files', 'paths'].includes(input.scope?.kind) ||
      (input.expected_revision !== undefined && typeof input.expected_revision !== 'string')) {
    throw new WorkspaceChangeError('INVALID_ARGUMENT', 'Expected a trash operation with an all_files or paths scope.')
  }
  const paths = input.scope.kind === 'paths' ? inputPaths(input.scope.paths) : undefined
  if (paths?.length === 0) throw new WorkspaceChangeError('INVALID_ARGUMENT', 'Provide at least one workspace file path.')
  return { paths, exclusions: new Set(input.exclude_paths === undefined ? [] : inputPaths(input.exclude_paths)) }
}

function isExcluded(path: string, exclusions: Set<string>): boolean {
  for (let part = path; part !== WORKSPACE_ROOT; part = parent(part)) {
    if (exclusions.has(part)) return true
  }
  return false
}

function validateRef(ref: string) {
  if (typeof ref !== 'string' || !/^[a-zA-Z0-9_-]{1,128}$/.test(ref)) {
    throw new WorkspaceChangeError('INVALID_ARGUMENT', 'Expected a workspace operation reference.')
  }
}

const bytesEqual = (a: Uint8Array, b: Uint8Array) => a.length === b.length && a.every((value, index) => value === b[index])
async function digest(bytes: Uint8Array<ArrayBuffer>): Promise<string> {
  const hash = await crypto.subtle.digest('SHA-256', bytes)
  return Array.from(new Uint8Array(hash), value => value.toString(16).padStart(2, '0')).join('')
}

/** The caller holds the workspace mutation gate around every service call. The
 * persistence queue serializes checkpoints and the final IDB revision check is
 * atomic with the durable file and receipt changes. */
export function createWorkspaceChanges(fs: ChangeFs, persistence: WorkspacePersistence, options: WorkspaceChangeOptions = {}): WorkspaceChanges {
  const plans = new Map<string, Plan>()
  const now = options.now ?? Date.now
  const ttl = options.planTtlMs ?? PLAN_TTL_MS

  const assertWorkspace = (owner: WorkspaceChangeOwner) => {
    if (!persistence.workspaceId) throw new WorkspaceChangeError('PERSISTENCE_UNAVAILABLE', 'Durable workspace storage is unavailable.')
    if (owner.workspaceId !== persistence.workspaceId) {
      throw new WorkspaceChangeError('WORKSPACE_MISMATCH', 'The connected workspace has changed.')
    }
  }

  const withStorage = async <T,>(owner: WorkspaceChangeOwner, task: (storage: WorkspaceChangeStorage) => Promise<T>, operationRef?: string) => {
    assertWorkspace(owner)
    try {
      return await persistence.withChangeStorage(task)
    } catch (error) {
      if (error instanceof WorkspaceChangeError) throw error
      if (error instanceof WorkspaceRevisionConflict) throw stale(operationRef)
      throw new WorkspaceChangeError('PERSISTENCE_FAILED', 'The workspace operation could not be completed. Check workspace storage and try again.', operationRef)
    }
  }

  const lstat = (path: string): EntryStat | undefined => {
    if (!fs.lstat) throw unsafePath()
    try { return fs.lstat(path) } catch (error) {
      if ((error as { errno?: number })?.errno === FS_ERRNO.ENOENT) return undefined
      throw error
    }
  }

  const assertRoot = () => { if (typeOf(lstat(WORKSPACE_ROOT)) !== DIR) throw unsafePath() }

  /** A missing component ends the walk. Each existing ancestor is a real directory. */
  const checkedStat = (path: string) => {
    assertRoot()
    let part = WORKSPACE_ROOT
    for (const segment of relative(path).split('/')) {
      part += '/' + segment
      const st = lstat(part)
      if (!st || part === path) return st
      if (typeOf(st) !== DIR) throw unsafePath()
    }
  }

  const listFiles = () => {
    assertRoot()
    const dirs = [WORKSPACE_ROOT]
    const files = new Map<string, EntryStat>()
    while (dirs.length) {
      const dir = dirs.pop()!
      for (const name of fs.readdir(dir)) {
        if (name === '.' || name === '..') continue
        if (name.includes('/')) throw unsafePath()
        let path: string
        try { path = workspacePath(`${dir}/${name}`) } catch { throw unsafePath() }
        const st = lstat(path)
        if (st && typeOf(st) === FILE) files.set(path, st)
        if (typeOf(st) === DIR) dirs.push(path)
      }
    }
    return files
  }

  const selected = (scope: Scope, files: Map<string, EntryStat>) => {
    const paths = (scope.paths ?? [...files.keys()].sort()).filter(path => !isExcluded(path, scope.exclusions))
    if (paths.some(path => !files.has(path))) throw unsafePath()
    if (paths.length > MAX_PLAN_FILES) {
      throw new WorkspaceChangeError('INVALID_ARGUMENT', `The plan is limited to ${MAX_PLAN_FILES} files. Narrow its scope.`)
    }
    return paths
  }

  const capture = (path: string, st: EntryStat): WorkspaceTrashFile => {
    const current = checkedStat(path)
    if (!current || workspaceFileStamp(current) !== workspaceFileStamp(st)) throw stale()
    const bytes = new Uint8Array(fs.readFile(path))
    if (bytes.length !== st.size) throw stale()
    return { path, bytes, mtime: st.mtime.getTime() }
  }

  const checkWritable = async (storage: WorkspaceChangeStorage) => {
    if (persistence.needsReload) throw new WorkspaceChangeError('PERSISTENCE_UNAVAILABLE', 'Reload the workspace before making another change.')
    await storage.checkRevision()
    if (persistence.blocked) throw new WorkspaceChangeError('PERSISTENCE_UNAVAILABLE', 'Workspace storage is read-only.')
  }

  const baseResult = (operation: Operation, workspaceId: string, receiptId: string): WorkspaceChangeResult => ({
    operation, receipt_id: receiptId, operation_ref: operation === 'restore' ? RESTORE_PREFIX + receiptId : receiptId,
    workspace_id: workspaceId, workspace_revision: persistence.revision,
    effect_state: 'no_change', persistence: 'not_committed', removed_count: 0, restored_count: 0,
    remaining_count: 0, conflicts: [], conflict_count: 0, receipt_state: 'not_committed',
  })

  const committed = (receipt: WorkspaceStoredReceipt, operation: Operation): WorkspaceChangeResult => {
    const restore = operation === 'restore'
    return {
      ...baseResult(operation, receipt.owner.workspaceId, receipt.id),
      workspace_revision: workspaceRevision(restore ? receipt.revision : receipt.trashRevision),
      effect_state: persistence.needsReload ? 'unknown' : receipt.fileCount ? 'committed' : 'no_change',
      persistence: persistence.needsReload ? 'needs_reload' : 'committed',
      removed_count: restore ? 0 : receipt.fileCount,
      restored_count: restore ? receipt.fileCount : 0,
      remaining_count: restore ? receipt.remainingCount : receipt.trashRemainingCount,
      ...(receipt.paths?.length ? restore
        ? { restored_paths: receipt.paths.slice(0, MAX_SAMPLE_PATHS).map(relative) }
        : { removed_paths: receipt.paths.slice(0, MAX_SAMPLE_PATHS).map(relative) } : {}),
      receipt_state: receipt.state,
    }
  }

  const uncommitted = (owner: WorkspaceChangeOwner, receiptId: string, operation: Operation, receipt?: WorkspaceStoredReceipt): WorkspaceChangeResult => ({
    ...baseResult(operation, owner.workspaceId, receiptId),
    remaining_count: listFiles().size,
    receipt_state: receipt?.state ?? 'not_committed',
  })

  const restoreConflict = (path: string) => {
    // Validate persisted paths as a separate trust boundary before touching MEMFS.
    try { if (workspacePath(path) !== path) throw unsafePath() } catch { throw unsafePath() }
    try { return checkedStat(path) !== undefined } catch (error) {
      if (error instanceof WorkspaceChangeError && error.code === 'UNSAFE_PATH') return true
      throw error
    }
  }

  const finish = (operation: Operation, result: Awaited<ReturnType<WorkspaceChangeStorage['commit']>>) => {
    const value = committed(result.receipt, operation)
    return result.reconciled ? value : { ...value, effect_state: 'unknown', persistence: 'needs_reload' } as const
  }

  return {
    get revision() { return persistence.revision },
    async plan(owner, input) {
      owner = { ...owner }
      const scope = inputScope(input)
      const expected = input.expected_revision
      return withStorage(owner, async storage => {
        await checkWritable(storage)
        const revision = persistence.revision
        if (expected !== undefined && expected !== revision) throw stale()
        for (const [id, plan] of plans) if (now() >= plan.expiresAt) plans.delete(id)
        const files = listFiles()
        const paths = selected(scope, files)
        const manifest: ManifestFile[] = []
        let totalBytes = 0
        for (const path of paths) {
          const st = files.get(path)!
          const file = capture(path, st)
          manifest.push({ path, stamp: workspaceFileStamp(st), size: st.size, digest: await digest(file.bytes) })
          totalBytes += st.size
        }
        const id = 'plan_' + workspaceOpaqueId()
        const expiresAt = now() + ttl
        if (plans.size >= MAX_PLANS) plans.delete(plans.keys().next().value!)
        plans.set(id, { owner, scope, manifest, revision, expiresAt })
        return {
          operation: 'trash', plan_id: id, workspace_id: owner.workspaceId, workspace_revision: revision,
          file_count: manifest.length, total_bytes: totalBytes, sample_paths: paths.slice(0, MAX_SAMPLE_PATHS).map(relative),
          excluded_count: scope.exclusions.size,
          excluded_paths: [...scope.exclusions].sort().slice(0, MAX_SAMPLE_PATHS).map(relative),
          expires_at: new Date(expiresAt).toISOString(),
        }
      })
    },
    async apply(owner, planId) {
      owner = { ...owner }
      validateRef(planId)
      return withStorage(owner, async storage => {
        const prior = await storage.receipt(planId)
        if (prior) {
          if (!sameOwner(owner, prior.owner)) throw stale()
          return committed(prior, 'trash')
        }
        const plan = plans.get(planId)
        if (!plan || !sameOwner(owner, plan.owner)) throw stale()
        await checkWritable(storage)
        if (now() >= plan.expiresAt || plan.revision !== persistence.revision) throw stale(planId)

        const current = listFiles()
        let paths: string[]
        try { paths = selected(plan.scope, current) } catch { throw stale(planId) }
        if (paths.length !== plan.manifest.length) throw stale(planId)
        const files: WorkspaceTrashFile[] = []
        for (const [index, expected] of plan.manifest.entries()) {
          const path = paths[index]
          const st = current.get(path)!
          if (path !== expected.path || workspaceFileStamp(st) !== expected.stamp || st.size !== expected.size) throw stale(planId)
          const file = capture(path, st)
          if (await digest(file.bytes) !== expected.digest) throw stale(planId)
          files.push(file)
        }
        // Recheck after hashing, immediately before queuing the durable write.
        const verify = (live: Map<string, EntryStat>) => {
          let livePaths: string[]
          try { livePaths = selected(plan.scope, live) } catch { throw stale(planId) }
          if (livePaths.length !== files.length) throw stale(planId)
          for (const [index, file] of files.entries()) {
            const st = live.get(file.path)
            if (livePaths[index] !== file.path || !st || workspaceFileStamp(st) !== plan.manifest[index].stamp ||
                !bytesEqual(file.bytes, capture(file.path, st).bytes)) throw stale(planId)
          }
        }
        const precommit = listFiles()
        verify(precommit)
        if (now() >= plan.expiresAt) throw stale(planId)
        const remainingCount = precommit.size - files.length
        const result = await storage.commit({ operation: 'trash', id: planId, owner, files, remainingCount }, async () => {
          verify(listFiles())
          for (const file of files) fs.unlink(file.path)
          if (files.some(file => checkedStat(file.path)) || listFiles().size !== remainingCount) throw unsafePath()
          if (files.length) await options.onReconciled?.('trash', paths, planId)
        })
        plans.delete(planId)
        return finish('trash', result)
      }, planId)
    },
    async restore(owner, receiptId) {
      owner = { ...owner }
      validateRef(receiptId)
      return withStorage(owner, async storage => {
        const receipt = await storage.receipt(receiptId)
        if (!receipt || !sameWorkspace(owner, receipt.owner)) throw notFound()
        if (receipt.state === 'restored' || receipt.state === 'no_change') return committed(receipt, 'restore')
        await checkWritable(storage)
        const files = await storage.trash(receiptId)
        if (files.length !== receipt.fileCount) throw new WorkspaceChangeError('PERSISTENCE_FAILED', 'The saved trash batch is incomplete.')
        const current = listFiles()
        const conflicts = files.filter(file => restoreConflict(file.path)).map(file => relative(file.path)).sort()
        if (conflicts.length) {
          return {
            ok: false,
            code: 'RESTORE_CONFLICT',
            message: 'One or more destinations already exist; the trash batch is intact and no file was restored.',
            ...baseResult('restore', owner.workspaceId, receiptId), receipt_state: receipt.state,
            remaining_count: current.size, conflicts: conflicts.slice(0, MAX_SAMPLE_PATHS), conflict_count: conflicts.length,
          }
        }
        const remainingCount = current.size + files.length
        const result = await storage.commit({ operation: 'restore', receipt, files, remainingCount }, async () => {
          if (files.some(file => restoreConflict(file.path))) throw unsafePath()
          for (const file of files) {
            fs.mkdirTree(parent(file.path))
            fs.writeFile(file.path, file.bytes)
            if (Number.isFinite(file.mtime)) fs.utime?.(file.path, file.mtime, file.mtime)
          }
          if (files.some(file => typeOf(checkedStat(file.path)) !== FILE || !bytesEqual(file.bytes, fs.readFile(file.path))) ||
              listFiles().size !== remainingCount) throw unsafePath()
          await options.onReconciled?.('restore', files.map(file => file.path), receiptId)
        })
        return finish('restore', result)
      }, RESTORE_PREFIX + receiptId)
    },
    async status(owner, operationRef) {
      owner = { ...owner }
      validateRef(operationRef)
      const restore = operationRef.startsWith(RESTORE_PREFIX)
      const receiptId = restore ? operationRef.slice(RESTORE_PREFIX.length) : operationRef
      return withStorage(owner, async storage => {
        const receipt = await storage.receipt(receiptId)
        if (receipt) {
          if (!sameWorkspace(owner, receipt.owner)) throw notFound()
          if (restore && receipt.state === 'trashed') return uncommitted(owner, receiptId, 'restore', receipt)
          return committed(receipt, restore ? 'restore' : 'trash')
        }
        const plan = plans.get(receiptId)
        if (!plan || !sameWorkspace(owner, plan.owner)) throw notFound()
        return uncommitted(owner, receiptId, restore ? 'restore' : 'trash')
      }, operationRef)
    },
  }
}
