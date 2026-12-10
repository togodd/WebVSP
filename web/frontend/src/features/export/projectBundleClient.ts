/**
 * Unified Project Bundle (.zip) Export & Import client (B2):
 * - Online: bundles backend DB + LangGraph checkpoints + artifacts + uploads + browser /work + live model.
 * - Offline: gracefully degrades to a self-contained browser /work + live model .zip archive.
 * - Import: restores backend state (if connected & present) + browser /work files + live model.
 */
import { agentFetch } from '../../agent/httpClient'
import { useLiveSyncStore } from '../../agent/liveSync'
import { useAgent } from '../../agent/store'
import {
  engineListFiles,
  engineWriteFile,
  readEngineFile,
  restoreCheckpointModel,
  runWithoutWorkspaceSyncHook,
  snapshotModel,
} from '../../api/wasmEngine'
import { WORKSPACE_ROOT } from '../../api/workspacePath'
import { buildZipArchive, readZipArchive, type ZipEntry } from '../../api/zipArchive'
import { base64ToBytes } from '../../lib/crypto'
import { triggerBlobDownload } from '../../lib/download'
import { useStore } from '../../store'
import { useWorkspaceFiles } from '../../workspace/store'

async function collectBrowserWorkspaceEntries(): Promise<{
  entries: ZipEntry[]
  workspaceCount: number
  hasLiveModel: boolean
  liveModelName: string | null
}> {
  const entries: ZipEntry[] = []
  const files = await engineListFiles(WORKSPACE_ROOT)
  for (const f of files) {
    if (!f.path.startsWith(`${WORKSPACE_ROOT}/`)) continue
    const rel = f.path.slice(`${WORKSPACE_ROOT}/`.length)
    if (!rel) continue
    try {
      const bytes = await readEngineFile(f.path)
      entries.push({ name: `workspace/${rel}`, data: bytes })
    } catch {
      /* skip unreadable transient file */
    }
  }

  let hasLiveModel = false
  let liveModelName: string | null = null
  const tree = useStore.getState().tree
  if (tree && tree.geoms.length > 0) {
    try {
      const snap = await snapshotModel()
      const rawName = (tree.fileName || snap.name || 'model.vsp3').split(/[\\/]/).pop() || 'model.vsp3'
      const safeName = rawName.toLowerCase().endsWith('.vsp3') ? rawName : `${rawName}.vsp3`
      entries.push({ name: `live_model/${safeName}`, data: snap.bytes })
      hasLiveModel = true
      liveModelName = safeName
    } catch {
      /* ignore if live model cannot be snapshotted */
    }
  }
  return { entries, workspaceCount: files.length, hasLiveModel, liveModelName }
}

export interface BundleOperationSummary {
  mode: 'full' | 'backend_only' | 'workspace_only'
  filename?: string
  projectId?: string
  projectName?: string
  workspaceFiles: number
  restoredLiveModel: boolean
}

export interface BundleExportTarget {
  projectId: string
  projectName?: string
  requireBackend?: boolean
}

export async function exportProjectBundle(
  signal?: AbortSignal,
  target?: BundleExportTarget,
): Promise<BundleOperationSummary> {
  const { connected, projectId: activeProjectId, project, projects } = useAgent.getState()
  const exportProjectId = target?.projectId ?? activeProjectId
  const isActiveTarget = !target || target.projectId === activeProjectId
  const matchedProjName = projects.find((p) => p.id === exportProjectId)?.name
  const resolvedName =
    target?.projectName ??
    (isActiveTarget ? project?.project.name : matchedProjName) ??
    matchedProjName ??
    'webvsp_project'

  // Non-active project export reads backend project records only without disturbing active /work.
  if (!isActiveTarget) {
    if (!connected || !exportProjectId) {
      throw new Error('Backend agent is offline; cannot export a non-active project.')
    }
    const res = await agentFetch(
      `/api/projects/${encodeURIComponent(exportProjectId)}/bundle/export`,
      { method: 'POST', signal },
    )
    if (!res.ok) {
      throw new Error(`Project bundle export failed (HTTP ${res.status})`)
    }
    const blob = await res.blob()
    const filename =
      res.headers.get('X-WebVSP-Bundle-Filename') ||
      `${resolvedName.replace(/[^A-Za-z0-9._-]+/g, '_')}_bundle.zip`
    triggerBlobDownload(blob, filename)
    return {
      mode: 'backend_only',
      filename,
      projectId: exportProjectId,
      projectName: resolvedName,
      workspaceFiles: 0,
      restoredLiveModel: false,
    }
  }

  const { entries, workspaceCount, hasLiveModel, liveModelName } =
    await collectBrowserWorkspaceEntries()
  if (signal?.aborted) throw new DOMException('Export cancelled', 'AbortError')

  if (connected && exportProjectId) {
    const wsZip = buildZipArchive(entries)
    const form = new FormData()
    form.append('workspace_zip', new Blob([wsZip], { type: 'application/zip' }), 'workspace.zip')
    const res = await agentFetch(
      `/api/projects/${encodeURIComponent(exportProjectId)}/bundle/export`,
      { method: 'POST', body: form, signal },
    )
    if (!res.ok) {
      throw new Error(`Project bundle export failed (HTTP ${res.status}) — backend ledger/threads were NOT backed up`)
    }
    const blob = await res.blob()
    const filename =
      res.headers.get('X-WebVSP-Bundle-Filename') ||
      `${resolvedName.replace(/[^A-Za-z0-9._-]+/g, '_')}_bundle.zip`
    triggerBlobDownload(blob, filename)
    return {
      mode: 'full',
      filename,
      projectId: exportProjectId,
      projectName: resolvedName,
      workspaceFiles: workspaceCount,
      restoredLiveModel: hasLiveModel,
    }
  }

  if (target?.requireBackend) {
    throw new Error('Backend agent is offline; full project backup (ledger/threads/knowledge) could not be completed.')
  }

  // Offline browser-only bundle
  const manifest = {
    schema_version: 1,
    bundle_type: 'webvsp-project-bundle',
    exported_at: new Date().toISOString(),
    has_backend: false,
    has_workspace: workspaceCount > 0,
    has_live_model: hasLiveModel,
    live_model_name: liveModelName,
    workspace_file_count: workspaceCount,
  }
  const enc = new TextEncoder()
  const manifestBytes = enc.encode(JSON.stringify(manifest, null, 2))
  const manifestBuf = new Uint8Array(new ArrayBuffer(manifestBytes.byteLength))
  manifestBuf.set(manifestBytes)
  const zip = buildZipArchive([{ name: 'bundle_manifest.json', data: manifestBuf }, ...entries])
  const filename = `webvsp_workspace_${new Date().toISOString().slice(0, 10)}.zip`
  triggerBlobDownload(new Blob([zip], { type: 'application/zip' }), filename)
  return {
    mode: 'workspace_only',
    filename,
    workspaceFiles: workspaceCount,
    restoredLiveModel: hasLiveModel,
  }
}

export async function importProjectBundle(file: File, signal?: AbortSignal): Promise<BundleOperationSummary> {
  const { connected } = useAgent.getState()
  if (connected) {
    const form = new FormData()
    form.append('file', file, file.name)
    const res = await agentFetch('/api/projects/bundle/import', {
      method: 'POST',
      body: form,
      signal,
    })
    if (!res.ok) {
      let msg = `Project bundle import failed (HTTP ${res.status})`
      try {
        const body = (await res.json()) as { detail?: string }
        if (body.detail) msg = body.detail
      } catch {
        /* ignore */
      }
      throw new Error(msg)
    }
    const payload = (await res.json()) as {
      ok: boolean
      project: { id: string; name: string } | null
      imported_backend: boolean
      workspace_files: Array<{ path: string; base64: string }>
      live_model: { name: string; base64: string } | null
    }

    // Backend bundle import already wrote workspace files to the imported server project;
    // suppress reverse browser->server echo so we never write into the previously active project.
    const writeImportedFiles = async () => {
      for (const item of payload.workspace_files ?? []) {
        await engineWriteFile(item.path, base64ToBytes(item.base64))
      }
    }
    if (payload.project?.id) {
      await runWithoutWorkspaceSyncHook(writeImportedFiles)
    } else {
      await writeImportedFiles()
    }
    let restoredLiveModel = false
    if (payload.live_model?.base64) {
      await restoreCheckpointModel(base64ToBytes(payload.live_model.base64), payload.live_model.name)
      await useStore.getState().loadTree()
      useStore.getState().refitAll()
      restoredLiveModel = true
    }
    await useWorkspaceFiles.getState().refresh(true)
    if (payload.project?.id) {
      if (restoredLiveModel) {
        useLiveSyncStore.getState().markImportedProject(payload.project.id)
      }
      await useAgent.getState().refreshProjects()
      await useAgent.getState().selectProject(payload.project.id)
    }
    return {
      mode: payload.imported_backend ? 'full' : 'workspace_only',
      projectName: payload.project?.name,
      workspaceFiles: payload.workspace_files?.length ?? 0,
      restoredLiveModel,
    }
  }

  // Offline browser-only import
  if (signal?.aborted) throw new DOMException('Import cancelled', 'AbortError')
  const buf = await file.arrayBuffer()
  if (signal?.aborted) throw new DOMException('Import cancelled', 'AbortError')
  const entries = await readZipArchive(new Uint8Array(buf))
  let workspaceFiles = 0
  let restoredLiveModel = false
  for (const entry of entries) {
    if (signal?.aborted) throw new DOMException('Import cancelled', 'AbortError')
    if (entry.name.startsWith('workspace/')) {
      const rel = entry.name.slice('workspace/'.length)
      if (!rel || rel.endsWith('/')) continue
      await engineWriteFile(`${WORKSPACE_ROOT}/${rel}`, entry.data)
      workspaceFiles++
    }
  }
  const liveEntry = entries.find((e) => e.name.startsWith('live_model/') && !e.name.endsWith('/'))
  if (liveEntry) {
    if (signal?.aborted) throw new DOMException('Import cancelled', 'AbortError')
    const name = liveEntry.name.slice('live_model/'.length) || 'Unnamed.vsp3'
    await restoreCheckpointModel(liveEntry.data, name)
    await useStore.getState().loadTree()
    useStore.getState().refitAll()
    restoredLiveModel = true
  }
  await useWorkspaceFiles.getState().refresh(true)
  return {
    mode: 'workspace_only',
    workspaceFiles,
    restoredLiveModel,
  }
}
