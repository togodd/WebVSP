/** Public reference-aircraft loading and personal /work/_templates persistence. */
import { useCandidateApply } from '../../agent/candidateApply'
import { useCandidateView } from '../../agent/candidateView'
import { checkedWorkspacePath } from '../../api/workspacePath'
import { openWorkspaceModel } from '../../workspace/openWorkspaceModel'
import {
  persistWorkspaceNow,
  restoreCheckpointModel,
  saveWorkspaceModel,
  workspaceEngineFs,
} from '../../api/wasmEngine'
import { useHistoryStore } from '../../domain/history/historyStore'
import { useStore } from '../../store'
import { useViewer } from '../../viewer/store'
import { useWorkspaceFiles } from '../../workspace/store'
import type { ComponentDomain } from './componentCatalog.generated'

import { useComponentManifestStore } from './componentManifestStore'

export function resetTransientModelState(): void {
  useViewer.getState().close()
  useCandidateView.getState().clear()
  useCandidateApply.getState().clearUndo()
  useHistoryStore.getState().clearCheckpoints()
  useComponentManifestStore.getState().clear()
}

async function loadPublicStarterVsp3(fileName: string): Promise<void> {
  const base = import.meta.env.BASE_URL || './'
  const url = `${base.endsWith('/') ? base : `${base}/`}starters/${encodeURIComponent(fileName)}`
  const res = await fetch(url, { cache: 'default' })
  if (!res.ok) throw new Error(`Failed to fetch starter model ${fileName} (HTTP ${res.status})`)
  const bytes = new Uint8Array(await res.arrayBuffer())
  if (!bytes.byteLength) throw new Error(`Starter model ${fileName} is empty`)
  // Validate before clearing transient state so an HTML/error response cannot wipe user work.
  const head = new TextDecoder('utf-8', { fatal: false }).decode(bytes.subarray(0, 256)).trimStart()
  if (!head.startsWith('<?xml') && !head.includes('<Vsp_Geometry')) {
    throw new Error(`Starter model ${fileName} is not a valid OpenVSP .vsp3 XML document`)
  }
  resetTransientModelState()
  await restoreCheckpointModel(bytes, fileName)
}

export interface StarterConfig {
  id: string
  fileName: string
  build: () => Promise<void>
}

/** Layer-3 public .vsp3 references: real models, never procedural stand-ins. */
export const STARTER_CONFIGS: StarterConfig[] = [
  { id: 'ref_b777_9x', fileName: 'Boeing_777-9x_ref.vsp3', build: () => loadPublicStarterVsp3('Boeing_777-9x_ref.vsp3') },
  { id: 'ref_twin_prop_52', fileName: 'industrial_52part_linked.vsp3', build: () => loadPublicStarterVsp3('industrial_52part_linked.vsp3') },
  { id: 'ref_ecrm_evtol', fileName: 'uber2.vsp3', build: () => loadPublicStarterVsp3('uber2.vsp3') },
]

export function starterConfigFor(id: string): StarterConfig | undefined {
  return STARTER_CONFIGS.find((item) => item.id === id)
}

export const PERSONAL_TEMPLATES_DIR = '/work/_templates'

export interface PersonalTemplateMetadata {
  name?: string
  domain?: ComponentDomain
  description?: string
  scope?: 'model' | 'branch'
}

export interface PersonalTemplate {
  name: string
  path: string
  size: number
  domain?: ComponentDomain
  description?: string
  scope?: 'model' | 'branch'
}

function metadataPath(path: string): string {
  return `${path}.component.json`
}

function readTemplateMetadata(fs: Awaited<ReturnType<typeof workspaceEngineFs>>, path: string): PersonalTemplateMetadata {
  const metaPath = metadataPath(path)
  if (!fs.analyzePath(metaPath).exists) return {}
  try {
    const parsed = JSON.parse(new TextDecoder().decode(fs.readFile(metaPath))) as PersonalTemplateMetadata
    return {
      ...(typeof parsed.name === 'string' && parsed.name.trim() ? { name: parsed.name.trim() } : {}),
      ...(typeof parsed.domain === 'string' ? { domain: parsed.domain } : {}),
      ...(typeof parsed.description === 'string' ? { description: parsed.description } : {}),
      ...(parsed.scope === 'model' || parsed.scope === 'branch' ? { scope: parsed.scope } : {}),
    }
  } catch {
    return {}
  }
}

export async function listPersonalTemplates(): Promise<PersonalTemplate[]> {
  const fs = await workspaceEngineFs()
  if (!fs.analyzePath(PERSONAL_TEMPLATES_DIR).exists) return []
  const dir = checkedWorkspacePath(fs, PERSONAL_TEMPLATES_DIR)
  const items: PersonalTemplate[] = []
  for (const name of fs.readdir(dir)) {
    if (name === '.' || name === '..' || !/\.vsp3$/i.test(name)) continue
    const path = checkedWorkspacePath(fs, `${dir}/${name}`)
    const st = fs.stat(path)
    if (!fs.isFile(st.mode)) continue
    const meta = readTemplateMetadata(fs, path)
    items.push({ ...meta, name: meta.name ?? name, path, size: st.size })
  }
  return items.sort((a, b) => a.name.localeCompare(b.name))
}

export async function saveCurrentAsPersonalTemplate(
  rawName: string,
  metadata: PersonalTemplateMetadata = {},
  precomputedBytes?: Uint8Array<ArrayBuffer>,
): Promise<PersonalTemplate> {
  const displayName = rawName.trim() || `template_${Date.now()}`
  const stem =
    displayName
      .replace(/\.vsp3$/i, '')
      .replace(/[^A-Za-z0-9._-]+/g, '_')
      .replace(/^[._-]+|[._-]+$/g, '') || `template_${Date.now()}`
  const fs = await workspaceEngineFs()
  fs.mkdirTree(PERSONAL_TEMPLATES_DIR)
  const path = checkedWorkspacePath(fs, `${PERSONAL_TEMPLATES_DIR}/${stem}.vsp3`, { missingLeaf: true })
  if (precomputedBytes) {
    fs.writeFile(path, precomputedBytes)
  } else {
    await saveWorkspaceModel(path)
  }
  const storedMeta: PersonalTemplateMetadata = { ...metadata, name: displayName }
  const metaPath = checkedWorkspacePath(fs, metadataPath(path), { missingLeaf: true })
  fs.writeFile(metaPath, new TextEncoder().encode(JSON.stringify(storedMeta, null, 2)))
  await persistWorkspaceNow().catch(() => {})
  void useWorkspaceFiles.getState().refresh(true)
  const st = fs.stat(path)
  return { ...storedMeta, name: displayName, path, size: st.size }
}

export async function openPersonalTemplate(path: string): Promise<void> {
  await openWorkspaceModel(path)
  useStore.getState().refitAll()
}

export async function deletePersonalTemplate(path: string): Promise<void> {
  const fs = await workspaceEngineFs()
  const checked = checkedWorkspacePath(fs, path)
  fs.unlink(checked)
  const metaPath = metadataPath(checked)
  if (fs.analyzePath(metaPath).exists) {
    const checkedMeta = checkedWorkspacePath(fs, metaPath)
    if (fs.isFile(fs.stat(checkedMeta).mode)) fs.unlink(checkedMeta)
  }
  await persistWorkspaceNow().catch(() => {})
  void useWorkspaceFiles.getState().refresh(true)
}
