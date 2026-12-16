import {
  engineMakeDir,
  engineWriteFile,
  readPersistedWorkspaceFile,
  runWithoutWorkspaceSyncHook,
  workspaceEngineFs,
} from '../api/wasmEngine'
import { checkedWorkspacePath, WORKSPACE_ROOT, workspacePath } from '../api/workspacePath'
import { base64ToBytes, sha256Hex } from '../lib/crypto'
import { t } from '../i18n'
import { useWorkspaceFiles } from '../workspace/store'

export interface BrowserRunTarget { session_id: string; project_id: string; run_id: string }

function pathUnderWorkspace(value: unknown) {
  if (typeof value !== 'string' || !value || value.startsWith('/')) throw new Error('Use a workspace-relative file path.')
  return workspacePath(value)
}

function readVersionedFile(path: string, fs: Awaited<ReturnType<typeof workspaceEngineFs>>) {
  const resolved = checkedWorkspacePath(fs, path, { allowRoot: false })
  const stat = fs.lstat!(resolved)
  if (!fs.isFile(stat.mode)) throw new Error('Expected a regular file.')
  if (stat.size > 2 * 1024 * 1024) throw new Error('This tool reads files up to 2 MiB.')
  return { stat, bytes: new Uint8Array(fs.readFile(resolved)) }
}

const fingerprint = sha256Hex

export async function runAgentWorkspace(api: string, _target: BrowserRunTarget, args: Record<string, unknown>) {
  switch (api) {
    case 'agent_workspace_mkdir': {
      const rawPath = String(args.path ?? '').trim()
      if (!rawPath || rawPath === '.' || rawPath === './' || rawPath === 'work' || rawPath === '/work' || rawPath === '/work/' || rawPath === 'work/') {
        return {
          summary: 'Workspace root /work already exists; save files directly under /work/<filename>.vsp3.',
          path: '',
          created_paths: [],
          effect_state: 'no_change',
        }
      }
      const relative = pathUnderWorkspace(args.path).slice(WORKSPACE_ROOT.length + 1)
      if (!relative) return { summary: 'Workspace root /work already exists.', path: '', created_paths: [], effect_state: 'no_change' }
      const segments = relative.split('/').filter(Boolean)
      let current = WORKSPACE_ROOT
      const createdPaths: string[] = []
      for (const segment of segments) {
        current = `${current}/${segment}`
        try {
          await runWithoutWorkspaceSyncHook(() => engineMakeDir(current))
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
      if (typeof encoded !== 'string' || encoded.length > 44 * 1024 * 1024) throw new Error('Expected a bounded byte payload.')
      const bytes = base64ToBytes(encoded)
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
      const evidence = { path: path.slice(WORKSPACE_ROOT.length + 1), expected_sha256: digest }
      try {
        await runWithoutWorkspaceSyncHook(() => engineWriteFile(path, bytes))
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
