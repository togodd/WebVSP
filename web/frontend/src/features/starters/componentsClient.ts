import { agentFetch } from '../../agent/httpClient'
import { useAgent } from '../../agent/store'
import { readEngineFile, snapshotModel } from '../../api/wasmEngine'
import {
  AIRFOIL_PRESET_SUMMARIES,
  COMPONENT_CATALOG,
  REFERENCE_AIRCRAFT,
  type AirfoilPresetSummary,
  type ComponentDefinition,
  type ComponentDomain,
} from './componentCatalog.generated'
import {
  deletePersonalTemplate,
  listPersonalTemplates,
  saveCurrentAsPersonalTemplate,
  type PersonalTemplateMetadata,
} from './starterRecipes'

export interface ComponentLibrarySnapshot {
  components: ComponentDefinition[]
  airfoils: AirfoilPresetSummary[]
  references: typeof REFERENCE_AIRCRAFT
  source: 'server' | 'generated'
}

export interface SavedComponent {
  id: string
  name: string
  domain?: ComponentDomain
  description?: string
  path?: string
  url?: string
  download_url?: string
  size?: number
  scope?: 'model' | 'branch'
  storage_scope?: 'global' | 'project'
  source: 'project' | 'personal'
  created_at?: string
}

export interface UploadComponentInput extends PersonalTemplateMetadata {
  name: string
  geomIds?: string[]
  projectId?: string | null
  bytes?: Uint8Array<ArrayBuffer>
  geomCount?: number
  sourceGeomName?: string
}

const REQUEST_TIMEOUT_MS = 4500

function record(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? value as Record<string, unknown>
    : undefined
}

function arrayFrom(value: unknown): unknown[] {
  if (Array.isArray(value)) return value
  const row = record(value)
  return row ? Object.values(row) : []
}

function firstArray(payload: Record<string, unknown>, keys: string[]): unknown[] {
  for (const key of keys) {
    const value = payload[key]
    if (Array.isArray(value)) return value
    const row = record(value)
    if (row) {
      for (const nested of Object.values(row)) {
        if (Array.isArray(nested)) return nested
      }
    }
  }
  return []
}

function isOfflineError(error: unknown): boolean {
  if (error instanceof TypeError) return true
  const status = (error as { status?: unknown } | undefined)?.status
  return status === 404 || status === 405 || status === 501 || status === 502 || status === 503 || status === 504
}

async function requestJson(url: string, init?: RequestInit): Promise<unknown> {
  const controller = new AbortController()
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS)
  try {
    const response = await agentFetch(url, {
      ...init,
      headers: { Accept: 'application/json', ...(init?.headers ?? {}) },
      signal: controller.signal,
    })
    if (!response.ok) {
      throw Object.assign(new Error(`Component request failed (HTTP ${response.status})`), { status: response.status })
    }
    return await response.json()
  } finally {
    clearTimeout(timer)
  }
}

function normalizeComponents(value: unknown): ComponentDefinition[] {
  return arrayFrom(value).filter((item): item is ComponentDefinition => {
    const row = record(item)
    return Boolean(row && typeof row.id === 'string' && typeof row.name === 'object' && Array.isArray(row.params))
  })
}

function normalizeAirfoils(value: unknown): AirfoilPresetSummary[] {
  return arrayFrom(value).filter((item): item is AirfoilPresetSummary => {
    const row = record(item)
    return Boolean(row && typeof row.id === 'string' && typeof row.name === 'string')
  })
}

function normalizeReferences(value: unknown): ComponentLibrarySnapshot['references'] {
  return arrayFrom(value).filter((item): item is ComponentLibrarySnapshot['references'][number] => {
    const row = record(item)
    return Boolean(row && typeof row.id === 'string' && typeof row.name === 'object')
  })
}

export function generatedComponentLibrary(): ComponentLibrarySnapshot {
  return {
    components: COMPONENT_CATALOG,
    airfoils: AIRFOIL_PRESET_SUMMARIES,
    references: REFERENCE_AIRCRAFT,
    source: 'generated',
  }
}

export async function loadComponentLibrary(): Promise<ComponentLibrarySnapshot> {
  const fallback = generatedComponentLibrary()
  try {
    let payload = record(await requestJson('/api/components/catalog').catch(() => null))
    if (!payload) payload = record(await requestJson('/api/components'))
    if (!payload) return fallback
    const components = normalizeComponents(firstArray(payload, ['components', 'component_catalog', 'catalog', 'items']))
    const airfoils = normalizeAirfoils(firstArray(payload, ['airfoils', 'airfoil_presets', 'presets']))
    const references = normalizeReferences(firstArray(payload, ['references', 'reference_aircraft', 'aircraft']))
    return {
      components: components.length ? components : fallback.components,
      airfoils: airfoils.length ? airfoils : fallback.airfoils,
      references: references.length ? references : fallback.references,
      source: components.length || airfoils.length || references.length ? 'server' : 'generated',
    }
  } catch {
    return fallback
  }
}

function normalizeSaved(value: unknown): SavedComponent[] {
  return arrayFrom(value).flatMap((item) => {
    const row = record(item)
    if (!row) return []
    const id = typeof row.id === 'string' ? row.id : ''
    const localizedName = record(row.name)
    const name = typeof row.name === 'string'
      ? row.name
      : localizedName && typeof localizedName.en === 'string'
        ? localizedName.en
        : ''
    const path = typeof row.path === 'string' ? row.path : undefined
    const url = typeof row.url === 'string' ? row.url : undefined
    const downloadUrl = typeof row.download_url === 'string'
      ? row.download_url
      : typeof row.file_url === 'string'
        ? row.file_url
        : undefined
    if (!name || (!id && !path && !url && !downloadUrl)) return []
    const domain = typeof row.domain === 'string' ? row.domain as ComponentDomain : undefined
    const storageScope = row.scope === 'global' || row.scope === 'project' ? row.scope : undefined
    const source = row.source === 'personal' || storageScope === 'global' ? 'personal' : 'project'
    const size = typeof row.size === 'number' ? row.size : typeof row.size_bytes === 'number' ? row.size_bytes : undefined
    return [{
      id: id || path || url || downloadUrl || name,
      name,
      ...(domain ? { domain } : {}),
      ...(typeof row.description === 'string' ? { description: row.description } : {}),
      ...(path ? { path } : {}),
      ...(url ? { url } : {}),
      ...(downloadUrl ? { download_url: downloadUrl } : {}),
      ...(size !== undefined ? { size } : {}),
      ...(storageScope ? { storage_scope: storageScope } : {}),
      source,
      ...(typeof row.created_at === 'string' ? { created_at: row.created_at } : {}),
    }]
  })
}

function personalAsSaved(template: Awaited<ReturnType<typeof listPersonalTemplates>>[number]): SavedComponent {
  return {
    id: `workspace:${template.path}`,
    name: template.name,
    path: template.path,
    size: template.size,
    source: 'personal',
    ...(template.domain ? { domain: template.domain } : {}),
    ...(template.description ? { description: template.description } : {}),
    ...(template.scope ? { scope: template.scope } : {}),
  }
}

export async function listSavedComponents(): Promise<SavedComponent[]> {
  let server: SavedComponent[] = []
  try {
    const projectId = useAgent.getState().projectId
    const query = projectId ? `?project_id=${encodeURIComponent(projectId)}` : ''
    const payload = record(await requestJson(`/api/components/user${query}`))
    server = payload ? normalizeSaved(firstArray(payload, ['items', 'components', 'saved', 'results'])) : []
  } catch {
    server = []
  }
  const personal = await listPersonalTemplates().catch(() => []).then((items) => items.map(personalAsSaved))
  const seen = new Set<string>()
  return [...server, ...personal].filter((item) => {
    const key = item.path ?? item.id
    if (seen.has(key)) return false
    seen.add(key)
    return true
  })
}

function componentSlug(name: string): string {
  const stem = name
    .trim()
    .replace(/\.vsp3$/i, '')
    .toLowerCase()
    .replace(/[^a-z0-9_-]+/g, '_')
    .replace(/^[^a-z0-9]+|[^a-z0-9]+$/g, '') || 'component'
  return `${stem.slice(0, 48)}_${Date.now().toString(36)}`.slice(0, 64)
}

export async function uploadComponentModel(input: UploadComponentInput): Promise<SavedComponent> {
  const bytes = input.bytes ?? (await snapshotModel()).bytes
  const file = new File([bytes], `${componentSlug(input.name)}.vsp3`, { type: 'application/xml' })
  const body = new FormData()
  body.set('file', file)
  body.set('name', input.name)
  body.set('domain', input.domain ?? 'payload')
  body.set('description', input.description ?? '')
  const projectId = input.projectId ?? useAgent.getState().projectId
  body.set('scope', projectId ? 'project' : 'global')
  if (projectId) body.set('project_id', projectId)
  if (typeof input.geomCount === 'number' && Number.isFinite(input.geomCount)) {
    body.set('geom_count', String(Math.max(0, Math.trunc(input.geomCount))))
  }
  if (input.sourceGeomName) body.set('source_geom_name', input.sourceGeomName)
  body.set('params_json', JSON.stringify({
    save_scope: input.scope ?? 'model',
    ...(input.geomIds?.length ? { geom_ids: input.geomIds } : {}),
  }))
  try {
    const payload = record(await requestJson('/api/components/user', { method: 'POST', body }))
    const single = payload && (typeof payload.id === 'string' || typeof payload.component_id === 'string')
      ? normalizeSaved([payload])[0]
      : undefined
    const saved = single ?? (payload ? normalizeSaved(firstArray(payload, ['item', 'component']))[0] : undefined)
    if (!saved) throw new Error('The component service returned an invalid receipt')
    return saved
  } catch (error) {
    if (!isOfflineError(error)) throw error
    if (input.scope === 'branch') throw error
    const template = await saveCurrentAsPersonalTemplate(input.name, {
      name: input.name,
      domain: input.domain,
      description: input.description,
      scope: input.scope,
    }, bytes)
    return personalAsSaved(template)
  }
}

export async function deleteSavedComponent(component: SavedComponent): Promise<void> {
  if (component.source === 'personal' && component.path) {
    await deletePersonalTemplate(component.path)
    return
  }
  if (!component.id || component.id.startsWith('workspace:')) {
    if (component.path) await deletePersonalTemplate(component.path)
    return
  }
  const storageScope = component.storage_scope ?? (component.source === 'personal' ? 'global' : 'project')
  const projectId = useAgent.getState().projectId
  const query = storageScope === 'project' && projectId ? `?project_id=${encodeURIComponent(projectId)}` : ''
  try {
    await requestJson(`/api/components/user/${storageScope}/${encodeURIComponent(component.id)}${query}`, { method: 'DELETE' })
  } catch (error) {
    if (!isOfflineError(error)) throw error
    if (component.path) await deletePersonalTemplate(component.path)
    else throw error
  }
}

export async function fetchSavedComponentBytes(component: SavedComponent): Promise<Uint8Array<ArrayBuffer>> {
  if (component.path?.startsWith('/work/')) return readEngineFile(component.path)
  const url = component.download_url ?? component.url
  if (url) {
    const response = await (url.startsWith('/') ? agentFetch(url) : fetch(url))
    if (!response.ok) throw new Error(`Component download failed (HTTP ${response.status})`)
    return new Uint8Array(await response.arrayBuffer())
  }
  if (component.id && !component.id.startsWith('workspace:')) {
    const storageScope = component.storage_scope ?? (component.source === 'personal' ? 'global' : 'project')
    const projectId = useAgent.getState().projectId
    const query = storageScope === 'project' && projectId ? `?project_id=${encodeURIComponent(projectId)}` : ''
    const response = await agentFetch(`/api/components/user/${storageScope}/${encodeURIComponent(component.id)}/file${query}`)
    if (!response.ok) throw new Error(`Component download failed (HTTP ${response.status})`)
    return new Uint8Array(await response.arrayBuffer())
  }
  throw new Error('Saved component has no downloadable .vsp3 payload')
}
