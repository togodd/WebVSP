import { agentWorkspaceChanges, engineListEntries, getEngineSessionId, withAgentWorkspaceMutation, workspaceEngineFs } from '../api/wasmEngine'
import { checkedWorkspacePath } from '../api/pythonSharedFs'
import { WORKSPACE_ROOT, workspaceFileStamp, workspacePath } from '../api/workspacePersistence'
import type { WorkspaceChangeInput, WorkspaceChangeResult } from '../api/workspaceChanges'
import { t } from '../i18n'
import { useWorkspaceFiles } from '../workspace/store'
import { useStore } from '../store'
import { markWorkspaceModelDeleted, useModelAssociation } from '../workspace/modelAssociation'
import { textWindow } from './workspaceText'

export interface BrowserRunTarget { session_id: string; project_id: string; run_id: string }

const associationReceipts = new Map<string, ReturnType<typeof useModelAssociation.getState>>()
const workspace = () => agentWorkspaceChanges({
  onReconciled(operation, paths, receiptId) {
    const current = useModelAssociation.getState()
    if (operation === 'trash' && current.path && paths.includes(current.path)) {
      if (current.status === 'present') associationReceipts.set(receiptId, current)
      markWorkspaceModelDeleted(current.path)
    } else if (operation === 'restore') {
      const prior = associationReceipts.get(receiptId)
      associationReceipts.delete(receiptId)
      if (prior && current.status === 'missing' && current.path === prior.path && current.epoch === prior.epoch && current.vehicleId === prior.vehicleId) {
        useModelAssociation.setState({ status: 'present' })
      }
    }
    void useWorkspaceFiles.getState().refresh(true).catch(() => {})
  },
})

function describeResult(result: WorkspaceChangeResult) {
  const { operation, effect_state, persistence, receipt_state, removed_count, restored_count, remaining_count, conflict_count } = result
  const summary = effect_state === 'unknown' ? t('bridge.unknownOutcome')
    : conflict_count ? t('bridge.restoreConflict', { count: conflict_count })
    : persistence === 'not_committed' ? t('bridge.notCommitted')
    : operation === 'restore' ? t('bridge.restoredCount', { count: restored_count })
    : receipt_state === 'restored' ? t('bridge.batchRestored')
    : t('bridge.trashedCount', { removed: removed_count, remaining: remaining_count })
  return { ...result, summary, ...(effect_state === 'unknown' ? { next_action: 'reload_workspace' } : {}) }
}

function pathUnderWorkspace(value: unknown) {
  if (typeof value !== 'string' || !value || value.startsWith('/')) throw new Error('Use a workspace-relative file path.')
  return workspacePath(value)
}

function readVersionedFile(path: string, fs: Awaited<ReturnType<typeof workspaceEngineFs>>) {
  const resolved = checkedWorkspacePath(fs, path, { allowRoot: false })
  const stat = fs.lstat!(resolved)
  if (!fs.isFile(stat.mode)) throw new Error('Expected a regular file.')
  if (stat.size > 2 * 1024 * 1024) throw new Error('This tool reads UTF-8 files up to 2 MiB.')
  return { stat, bytes: new Uint8Array(fs.readFile(resolved)) }
}

async function fingerprint(bytes: Uint8Array<ArrayBuffer>) {
  const hash = await crypto.subtle.digest('SHA-256', bytes)
  return Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, '0')).join('')
}

export async function runAgentWorkspace(api: string, target: BrowserRunTarget, args: Record<string, unknown>) {
  const { changes, workspaceId, revision } = await workspace()
  const owner = { projectId: target.project_id, workspaceId, ownerToken: getEngineSessionId(), ownerRevision: 1, runId: target.run_id }
  switch (api) {
    case 'agent_workspace_list': {
      const root = args.path ? pathUnderWorkspace(args.path) : WORKSPACE_ROOT
      const fs = await workspaceEngineFs()
      checkedWorkspacePath(fs, root)
      const entries = (await engineListEntries(root)).filter(e => (args.recursive === true || !e.path.slice(root.length + 1).includes('/')) &&
        (typeof args.pattern !== 'string' || e.path.slice(WORKSPACE_ROOT.length + 1).toLowerCase().includes(args.pattern.toLowerCase())))
      entries.sort((a, b) => a.path.localeCompare(b.path))
      const paths = entries.map(e => `${e.path}\0${e.size}\0${+e.mtime}\0${e.isDir}`).join('\n')
      const scope = await fingerprint(new TextEncoder().encode(JSON.stringify([workspaceId, revision, root, args.recursive === true, args.pattern ?? null, paths])))
      const cursor = args.cursor === undefined ? undefined : /^(\d{1,7}):([a-f0-9]{64})$/.exec(String(args.cursor))
      if (cursor === null || (cursor && cursor[2] !== scope)) return { ok: false, code: 'STALE_CURSOR', message: 'Workspace results changed. Start at the first page.' }
      const offset = cursor ? Number(cursor[1]) : 0
      const file_count = entries.filter(e => !e.isDir).length
      const folder_count = entries.length - file_count
      // The caller chooses the page size; keep it bounded so a reply stays small.
      const requested = typeof args.limit === 'number' ? args.limit : Number(args.limit ?? 50)
      const limit = Number.isFinite(requested) ? Math.min(500, Math.max(1, Math.trunc(requested))) : 50
      const page = entries.slice(offset, offset + limit)
      return { summary: t('bridge.listed', { files: file_count, folders: folder_count }),
        file_count, folder_count, entry_count: entries.length, returned_count: page.length, workspace_revision: revision,
        entries: page.map(e => ({ path: e.path.slice(WORKSPACE_ROOT.length + 1), kind: e.isDir ? 'directory' : 'file', size: e.size })),
        next_cursor: offset + limit < entries.length ? `${offset + limit}:${scope}` : null }
    }
    case 'agent_workspace_plan_change': {
      const input = args as unknown as WorkspaceChangeInput
      const tree = useStore.getState().tree
      // A model opened through the test/agent file hook may not have an explicit
      // association, but its raw workspace path is still the live object to protect.
      const livePath = useModelAssociation.getState().path
        ?? (tree?.rawFileName?.startsWith(`${WORKSPACE_ROOT}/`) ? tree.rawFileName : null)
      if (input.scope?.kind === 'all_files' && livePath?.startsWith(`${WORKSPACE_ROOT}/`)) {
        const relative = livePath.slice(WORKSPACE_ROOT.length + 1)
        input.exclude_paths = [...new Set([...(input.exclude_paths ?? []), relative])]
      }
      const plan = await changes.plan(owner, input)
      return { ...plan, summary: t('bridge.plannedTrash', { count: plan.file_count }) }
    }
    case 'agent_workspace_apply_change':
      return describeResult(await withAgentWorkspaceMutation(() => changes.apply(owner, String(args.plan_id))))
    case 'agent_workspace_restore':
      return describeResult(await withAgentWorkspaceMutation(() => changes.restore(owner, String(args.receipt_id))))
    case 'agent_operation_get_receipt':
      return describeResult(await changes.status(owner, String(args.operation_ref)))
    case 'agent_workspace_read': {
      const path = pathUnderWorkspace(args.path)
      const fs = await workspaceEngineFs()
      const { bytes } = readVersionedFile(path, fs)
      const lines = new TextDecoder('utf-8', { fatal: true }).decode(bytes).split(/\r?\n/)
      const start = Number(args.line_start ?? 1), count = Number(args.line_count ?? 50)
      if (!Number.isInteger(start) || start < 1 || !Number.isInteger(count) || count < 1 || count > 200) throw new Error('Invalid line range.')
      const window = textWindow(lines, start, count)
      return { summary: t('bridge.readFile', { path: String(args.path) }), file_version: await fingerprint(bytes), ...window,
        byte_count: bytes.length }
    }
    case 'agent_workspace_write_text': {
      const fs = await workspaceEngineFs()
      const path = pathUnderWorkspace(args.path)
      const text = args.text
      if (typeof text !== 'string' || text.length > 64000) throw new Error('Expected a bounded text value.')
      const bytes = new TextEncoder().encode(text)
      return withAgentWorkspaceMutation(async () => {
        const resolved = checkedWorkspacePath(fs, path, { missingLeaf: true, allowRoot: false })
        if (args.mode === 'overwrite') {
          const prior = readVersionedFile(path, fs)
          if (await fingerprint(prior.bytes) !== args.expected_file_version || workspaceFileStamp(fs.lstat!(resolved)) !== workspaceFileStamp(prior.stat)) {
            return { ok: false, code: 'STALE_FILE', message: 'The file changed. Read it again.', effect_state: 'no_change' }
          }
        } else if (args.mode !== 'create' || fs.analyzePath(resolved).exists) {
          return { ok: false, code: 'FILE_EXISTS', message: 'Choose a new path or use the versioned overwrite operation.', effect_state: 'no_change' }
        }
        await persistAgentText(fs, resolved, bytes)
        return { summary: t('bridge.wroteFile', { path: String(args.path) }), path, byte_count: bytes.length, file_version: await fingerprint(bytes), effect_state: 'committed' }
      })
    }
    case 'agent_workspace_mkdir': {
      const relative = pathUnderWorkspace(args.path).slice(WORKSPACE_ROOT.length + 1)
      if (!relative) return { ok: false, code: 'INVALID_PATH', message: 'Name a folder inside the workspace.', effect_state: 'no_change' }
      const { engineMakeDir } = await import('../api/wasmEngine')
      // engineMakeDir already guards the workspace and persists, so wrapping it in
      // withAgentWorkspaceMutation would trip its own "an update is in progress" check.
      const segments = relative.split('/').filter(Boolean)
      let current = WORKSPACE_ROOT
      const createdPaths: string[] = []
      for (const segment of segments) {
        current = `${current}/${segment}`
        try {
          await engineMakeDir(current)
          createdPaths.push(current.slice(WORKSPACE_ROOT.length + 1))
        } catch (error) {
          const message = error instanceof Error ? error.message : String(error)
          if (/Already exists/.test(message)) continue
          // A later segment can fail after an earlier parent was created. Never call
          // that "no_change": the caller must verify the partial tree.
          return { ok: false, code: 'MKDIR_FAILED', message, created_paths: createdPaths,
            effect_state: createdPaths.length ? 'unknown' : 'no_change' }
        }
      }
      void useWorkspaceFiles.getState().refresh(true).catch(() => {})
      return { summary: createdPaths.length ? t('bridge.createdDir', { path: relative }) : t('bridge.dirExists', { path: relative }),
        path: relative, created: createdPaths.length > 0, created_paths: createdPaths,
        effect_state: createdPaths.length ? 'committed' : 'no_change' }
    }
    case 'agent_workspace_write_bytes': {
      const fs = await workspaceEngineFs()
      const path = pathUnderWorkspace(args.path)
      const encoded = args.base64
      if (typeof encoded !== 'string' || encoded.length > 8 * 1024 * 1024) throw new Error('Expected a bounded byte payload.')
      const bytes = Uint8Array.from(atob(encoded), char => char.charCodeAt(0))
      const digest = await fingerprint(bytes)
      if (typeof args.sha256 === 'string' && args.sha256 && args.sha256 !== digest) {
        return { ok: false, code: 'DIGEST_MISMATCH', message: 'The bytes did not match their digest.', effect_state: 'no_change' }
      }
      // The parent may not exist yet: engineWriteFile creates it. Only ask whether the
      // target itself is already there, so an occupied path is still refused.
      const parent = path.slice(0, path.lastIndexOf('/'))
      const exists = (parent ? fs.analyzePath(parent).exists : true) && fs.analyzePath(path).exists
      if (exists && args.overwrite !== true) {
        return { ok: false, code: 'FILE_EXISTS', message: 'Choose a new path or pass overwrite with a version.', effect_state: 'no_change' }
      }
      if (exists && args.overwrite === true && typeof args.expected_file_version === 'string' && args.expected_file_version) {
        const prior = readVersionedFile(path, fs)
        if (await fingerprint(prior.bytes) !== args.expected_file_version) {
          return { ok: false, code: 'STALE_FILE', message: 'The target changed. Read its current file_version and retry.',
            effect_state: 'no_change' }
        }
      }
      const { engineWriteFile, readPersistedWorkspaceFile } = await import('../api/wasmEngine')
      const evidence = { path: path.slice(WORKSPACE_ROOT.length + 1), expected_sha256: digest }
      try {
        await engineWriteFile(path, bytes)
      } catch (error) {
        // A checkpoint can fail after the live file has already changed.
        const message = error instanceof Error ? error.message : String(error)
        return { ...evidence, ok: false, code: 'WRITE_FAILED',
          message: t('bridge.writeUnverified', { message }), effect_state: 'unknown',
          durability_status: 'unknown', durable_sha256: null }
      } finally {
        void useWorkspaceFiles.getState().refresh(true).catch(() => {})
      }
      let durableDigest: string | null
      try {
        const persisted = await readPersistedWorkspaceFile(path)
        durableDigest = persisted === null ? null : await fingerprint(persisted)
      } catch {
        return { ...evidence, ok: false, code: 'DURABLE_VERIFICATION_UNKNOWN',
          message: t('bridge.durableVerifyFailed'), effect_state: 'unknown',
          durability_status: 'unknown', durable_sha256: null }
      }
      if (durableDigest !== digest) {
        return { ...evidence, ok: false, code: durableDigest === null ? 'DURABLE_FILE_MISSING' : 'DURABLE_DIGEST_MISMATCH',
          message: durableDigest === null ? t('bridge.durableMissing') : t('bridge.durableMismatch'),
          effect_state: 'unknown', durability_status: 'mismatch', durable_sha256: durableDigest }
      }
      return { ...evidence, ok: true, summary: t('bridge.wroteAndVerified', { path: evidence.path }), byte_count: bytes.length,
        sha256: digest, file_version: digest, effect_state: 'committed', durability_status: 'verified', durable_sha256: durableDigest }
    }
    default: throw new Error('Unknown workspace operation.')
  }
}

async function persistAgentText(fs: Awaited<ReturnType<typeof workspaceEngineFs>>, path: string, bytes: Uint8Array<ArrayBuffer>) {
  const { persistWorkspaceNow } = await import('../api/wasmEngine')
  fs.writeFile(path, bytes)
  try { await persistWorkspaceNow() }
  catch { throw Object.assign(new Error('The file was written in this tab, but durable storage could not be verified.'), { code: 'OUTCOME_UNKNOWN' }) }
  void useWorkspaceFiles.getState().refresh(true).catch(() => {})
}

/** A user gesture in the receipt UI uses the same service and workspace boundary. */
export function restoreAgentWorkspaceBatch(projectId: string, expectedWorkspaceId: string, receiptId: string) {
  return workspace().then(({ workspaceId }) => {
    if (expectedWorkspaceId !== workspaceId) throw new Error('This receipt belongs to another browser workspace.')
    return runAgentWorkspace('agent_workspace_restore', {
      session_id: getEngineSessionId(), project_id: projectId, run_id: `ui_${receiptId}`,
    }, { receipt_id: receiptId }) as Promise<ReturnType<typeof describeResult>>
  })
}
