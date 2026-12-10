import { api } from '../../api/client'
import { checkedWorkspacePath } from '../../api/workspacePath'
import {
  persistWorkspaceNow,
  restoreCheckpointModel,
  workspaceEngineFs,
} from '../../api/wasmEngine'
import { useHistoryStore } from '../../domain/history/historyStore'
import { runSyncScript } from '../../python/pythonBridge'
import { useStore } from '../../store'
import type { AirfoilPreset, ComponentDefinition } from './componentCatalog.generated'
import {
  useComponentManifestStore,
  type ComponentParamValue,
  type ComponentSource,
  type InstalledComponentRecord,
} from './componentManifestStore'
import type { ComponentParamValues } from './componentParams'
import { fetchSavedComponentBytes, type SavedComponent } from './componentsClient'
import { resetTransientModelState } from './starterRecipes'

export interface ComponentMountOptions {
  parentId?: string | null
  mode?: string
  eta?: number
  pose?: Record<string, number>
}

export interface ComponentInsertResult {
  geomIds: string[]
  modelEpoch: string | null
  nativeResult: unknown
}

function pythonLiteral(value: unknown): string {
  if (value === null || value === undefined) return 'None'
  if (typeof value === 'boolean') return value ? 'True' : 'False'
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) throw new Error('Component parameters must be finite')
    return String(value)
  }
  if (typeof value === 'string') return JSON.stringify(value)
  if (Array.isArray(value)) return `[${value.map(pythonLiteral).join(',')}]`
  if (typeof value === 'object') {
    return `{${Object.entries(value as Record<string, unknown>).map(([key, item]) => `${pythonLiteral(key)}:${pythonLiteral(item)}`).join(',')}}`
  }
  throw new Error('Unsupported component parameter value')
}

async function runVspkit(expression: string): Promise<unknown> {
  const script = `import vspkit as vk; ${expression}`
  if (/[\r\n]/.test(script)) throw new Error('Component insertion scripts must be single-line')
  return runSyncScript(script)
}

function resultGeomIds(value: unknown): string[] {
  const ids: string[] = []
  const visit = (item: unknown, depth: number) => {
    if (depth > 4 || item === null || item === undefined) return
    if (typeof item === 'string') return
    if (Array.isArray(item)) {
      for (const child of item.slice(0, 64)) visit(child, depth + 1)
      return
    }
    const row = item as Record<string, unknown>
    for (const key of ['geom_ids', 'geometry_ids', 'inserted_ids', 'inserted_geom_ids', 'ids', 'geom_id', 'id']) {
      const value = row[key]
      if (typeof value === 'string' && value) ids.push(value)
      else if (Array.isArray(value)) {
        for (const child of value.slice(0, 64)) if (typeof child === 'string' && child) ids.push(child)
      }
    }
    for (const key of ['components', 'inserted', 'children', 'result', 'geometry']) visit(row[key], depth + 1)
  }
  visit(value, 0)
  return [...new Set(ids)]
}

function installationId(): string {
  return typeof crypto !== 'undefined' && 'randomUUID' in crypto
    ? crypto.randomUUID()
    : `component-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
}

function recordInstallation(input: Omit<InstalledComponentRecord, 'installation_id' | 'installed_at'>): void {
  useComponentManifestStore.getState().recordInsertion({
    ...input,
    installation_id: installationId(),
    installed_at: Date.now(),
  })
}

async function finishInsertion(options: {
  beforeIds: Set<string>
  beforeCount: number
  preferredIds: string[]
  selectId?: string | null
  label: string
  record: Omit<InstalledComponentRecord, 'installation_id' | 'installed_at' | 'geom_ids'>
  nativeResult: unknown
}): Promise<ComponentInsertResult> {
  const store = useStore.getState()
  await store.loadTree()
  let tree = useStore.getState().tree
  if (!tree) throw new Error('The engine did not return a model tree after insertion')
  const afterIds = new Set(tree.geoms.map((geom) => geom.id))
  const discovered = tree.geoms.map((geom) => geom.id).filter((id) => !options.beforeIds.has(id))
  const geomIds = [...new Set([
    ...options.preferredIds.filter((id) => afterIds.has(id)),
    ...discovered,
  ])]
  if (!geomIds.length) throw new Error('Component insertion completed without creating geometry')

  const selectedId = options.selectId && afterIds.has(options.selectId)
    ? options.selectId
    : geomIds[0]
  await api.pick(selectedId, false)
  await useStore.getState().loadTree()
  tree = useStore.getState().tree
  if (!tree) throw new Error('The engine did not return a model tree after selection')
  useStore.getState().select(selectedId)
  if (options.beforeCount === 0) useStore.getState().refitAll()

  useComponentManifestStore.getState().reconcileEpoch(tree.modelEpoch, tree.geoms.map((geom) => geom.id))
  recordInstallation({ ...options.record, geom_ids: geomIds })
  await useHistoryStore.getState().captureCheckpoint('manual', options.label)
  return { geomIds, modelEpoch: tree.modelEpoch ?? null, nativeResult: options.nativeResult }
}

export async function insertCatalogComponent(
  definition: ComponentDefinition,
  values: ComponentParamValues,
  mount: ComponentMountOptions,
  label: string,
): Promise<ComponentInsertResult> {
  const beforeTree = useStore.getState().tree
  const beforeIds = new Set(beforeTree?.geoms.map((geom) => geom.id) ?? [])
  const params: Record<string, ComponentParamValue> = { ...values }
  const callParams: Record<string, unknown> = { ...values }
  const parentId = mount.parentId ?? ''
  const anchor: Record<string, ComponentParamValue> = { mode: mount.mode ?? definition.mount_interface.default_mode }
  if (mount.eta !== undefined) anchor.eta = mount.eta
  const pose = mount.pose ?? {}
  const position = ['x', 'y', 'z'].map((key) => pose[key])
  const rotation = ['rx', 'ry', 'rz'].map((key) => pose[key])
  if (position.every((value) => typeof value === 'number' && Number.isFinite(value))) callParams.position = position as number[]
  if (rotation.every((value) => typeof value === 'number' && Number.isFinite(value))) callParams.rotation = rotation as number[]
  const nativeResult = await runVspkit(
    `vk.insert_component(component_id=${pythonLiteral(definition.id)}, parent=${pythonLiteral(parentId)}, anchor=${pythonLiteral(anchor)}, **${pythonLiteral(callParams)})`,
  )
  return finishInsertion({
    beforeIds,
    beforeCount: beforeTree?.geoms.length ?? 0,
    preferredIds: resultGeomIds(nativeResult),
    label,
    record: {
      component_id: definition.id,
      ...(definition.version ? { version: definition.version } : {}),
      name: definition.name.en,
      domain: definition.domain,
      parent_id: parentId || null,
      params,
      source: 'catalog' as ComponentSource,
    },
    nativeResult,
  })
}

export async function applyAirfoilPreset(
  preset: AirfoilPreset,
  geomId: string,
  stations: 'all' | number[],
  label: string,
): Promise<ComponentInsertResult> {
  const tree = useStore.getState().tree
  if (!tree?.geoms.some((geom) => geom.id === geomId)) throw new Error('Target WING no longer exists')
  const nativeResult = await runVspkit(
    `vk.apply_airfoil_preset(geom_id=${pythonLiteral(geomId)}, preset_name=${pythonLiteral(preset.id)}, stations=${pythonLiteral(stations)})`,
  )
  await useStore.getState().loadTree()
  const current = useStore.getState().tree
  if (!current) throw new Error('The engine did not return a model tree after applying the airfoil')
  useComponentManifestStore.getState().reconcileEpoch(current.modelEpoch, current.geoms.map((geom) => geom.id))
  recordInstallation({
    component_id: `airfoil:${preset.id}`,
    name: preset.name,
    geom_ids: [geomId],
    parent_id: current.geoms.find((geom) => geom.id === geomId)?.parent ?? null,
    params: { preset: preset.id, stations: stations === 'all' ? 'all' : JSON.stringify(stations) },
    source: 'airfoil',
  })
  await useHistoryStore.getState().captureCheckpoint('manual', label)
  return { geomIds: [geomId], modelEpoch: current.modelEpoch ?? null, nativeResult }
}

async function stageVsp3<T>(bytes: Uint8Array<ArrayBuffer>, operation: (path: string) => Promise<T>): Promise<T> {
  const fs = await workspaceEngineFs()
  const path = checkedWorkspacePath(
    fs,
    `/work/_tmp_insert_${Date.now()}_${Math.random().toString(36).slice(2, 8)}.vsp3`,
    { missingLeaf: true },
  )
  fs.writeFile(path, bytes)
  try {
    return await operation(path)
  } finally {
    if (fs.analyzePath(path).exists) {
      const checked = checkedWorkspacePath(fs, path)
      if (fs.isFile(fs.stat(checked).mode)) fs.unlink(checked)
    }
    await persistWorkspaceNow().catch(() => {})
  }
}

async function fetchPublicReference(fileName: string): Promise<Uint8Array<ArrayBuffer>> {
  const base = import.meta.env.BASE_URL || './'
  const url = `${base.endsWith('/') ? base : `${base}/`}starters/${encodeURIComponent(fileName)}`
  const response = await fetch(url)
  if (!response.ok) throw new Error(`Reference model download failed (HTTP ${response.status})`)
  return new Uint8Array(await response.arrayBuffer())
}

export async function insertVsp3Bytes(
  bytes: Uint8Array<ArrayBuffer>,
  name: string,
  parentId: string | null,
  label: string,
): Promise<ComponentInsertResult> {
  const beforeTree = useStore.getState().tree
  const beforeIds = new Set(beforeTree?.geoms.map((geom) => geom.id) ?? [])
  const parent = parentId ?? ''
  const nativeResult = await stageVsp3(bytes, (path) => runVspkit(
    `vk.insert_vsp3_component(${pythonLiteral(path)}, parent=${pythonLiteral(parent)})`,
  ))
  return finishInsertion({
    beforeIds,
    beforeCount: beforeTree?.geoms.length ?? 0,
    preferredIds: resultGeomIds(nativeResult),
    label,
    record: {
      component_id: `vsp3:${name}`,
      name,
      parent_id: parent || null,
      params: {},
      source: 'saved' as ComponentSource,
    },
    nativeResult,
  })
}

export async function insertSavedComponent(
  component: SavedComponent,
  parentId: string | null,
  label: string,
): Promise<ComponentInsertResult> {
  return insertVsp3Bytes(await fetchSavedComponentBytes(component), component.name, parentId, label)
}

export async function insertPublicReference(
  fileName: string,
  name: string,
  parentId: string | null,
  label: string,
): Promise<ComponentInsertResult> {
  return insertVsp3Bytes(await fetchPublicReference(fileName), name, parentId, label)
}

export async function openSavedComponentModel(component: SavedComponent): Promise<void> {
  const bytes = await fetchSavedComponentBytes(component)
  if (!bytes.byteLength) throw new Error('Saved component is empty')
  const head = new TextDecoder('utf-8', { fatal: false }).decode(bytes.subarray(0, 256)).trimStart()
  if (!head.startsWith('<?xml') && !head.includes('<Vsp_Geometry')) {
    throw new Error('Saved component is not an OpenVSP .vsp3 XML document')
  }
  resetTransientModelState()
  await restoreCheckpointModel(bytes, component.name)
  await useStore.getState().loadTree()
  useStore.getState().refitAll()
  useComponentManifestStore.getState().clear()
}
