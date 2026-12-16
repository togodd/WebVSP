import { useMemo, useState } from 'react'
import { agentFetch } from '../../agent/httpClient'
import { useAgent } from '../../agent/store'
import { checkedWorkspacePath } from '../../api/workspacePath'
import { persistWorkspaceNow, snapshotModel, workspaceEngineFs } from '../../api/wasmEngine'
import { Button } from '../../design-system/primitives'
import { useT, type I18nKey } from '../../i18n'
import { runSyncScript } from '../../python/pythonBridge'
import { useStore } from '../../store'
import { useWorkspaceFiles } from '../../workspace/store'

type SaveDomain = 'fuselage' | 'wing' | 'empennage' | 'propulsion' | 'landing_gear' | 'payload' | 'cabin'

const DOMAINS: Array<{ value: SaveDomain; labelKey: I18nKey }> = [
  { value: 'fuselage', labelKey: 'starter.domain.fuselage' },
  { value: 'wing', labelKey: 'starter.domain.wing' },
  { value: 'empennage', labelKey: 'starter.domain.empennage' },
  { value: 'propulsion', labelKey: 'starter.domain.propulsion' },
  { value: 'landing_gear', labelKey: 'starter.domain.landingGear' },
  { value: 'payload', labelKey: 'starter.domain.payload' },
  { value: 'cabin', labelKey: 'starter.domain.cabin' },
]

function defaultDomain(type: string | undefined): SaveDomain {
  const normalized = (type ?? '').toUpperCase()
  if (normalized.includes('WING')) return 'wing'
  if (normalized.includes('FUSE') || normalized.includes('POD') || normalized.includes('BOR') || normalized.includes('BODY')) return 'fuselage'
  if (normalized.includes('PROP') || normalized.includes('DUCT')) return 'propulsion'
  if (normalized.includes('GEAR')) return 'landing_gear'
  if (normalized.includes('HUMAN')) return 'cabin'
  return 'payload'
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

function offlineError(error: unknown): boolean {
  if (error instanceof TypeError) return true
  const status = (error as { status?: unknown } | undefined)?.status
  return status === 404 || status === 501 || status === 502 || status === 503 || status === 504
}

async function exportBranchBytes(geomIds: string[]): Promise<Uint8Array<ArrayBuffer>> {
  const fs = await workspaceEngineFs()
  const path = checkedWorkspacePath(
    fs,
    `/work/_tmp_branch_${Date.now()}_${Math.random().toString(36).slice(2, 8)}.vsp3`,
    { missingLeaf: true },
  )
  const idsLiteral = JSON.stringify(geomIds)
  const script = `import openvsp as vsp; idx=19; prev=[g for g in vsp.FindGeoms() if vsp.GetSetFlag(g,idx)]; [vsp.SetSetFlag(g,idx,g in ${idsLiteral}) for g in vsp.FindGeoms()]; vsp.WriteVSPFile(${JSON.stringify(path)},idx); [vsp.SetSetFlag(g,idx,g in prev) for g in vsp.FindGeoms()]`
  try {
    await runSyncScript(script)
    const raw = fs.readFile(path)
    const copy = new Uint8Array(new ArrayBuffer(raw.byteLength))
    copy.set(raw)
    return copy
  } finally {
    try {
      if (fs.analyzePath(path).exists) fs.unlink(path)
    } catch { /* ignore cleanup errors */ }
  }
}

export function SaveAsComponentForm({ onClose, onSaved }: { onClose: () => void; onSaved: (name: string) => void }) {
  const t = useT()
  const tree = useStore((s) => s.tree)
  const selectedId = useStore((s) => s.selectedId)
  const rootId = tree?.active[0] ?? selectedId ?? ''
  const root = tree?.geoms.find((geom) => geom.id === rootId)

  const selectedBranch = useMemo(() => {
    if (!tree?.geoms.length || !rootId) return []
    const childrenByParent = new Map<string, string[]>()
    for (const geom of tree.geoms) {
      if (!geom.parent) continue
      const list = childrenByParent.get(geom.parent) ?? []
      list.push(geom.id)
      childrenByParent.set(geom.parent, list)
    }
    const result: string[] = []
    const queue = [rootId]
    const seen = new Set<string>()
    while (queue.length) {
      const id = queue.shift()!
      if (seen.has(id)) continue
      seen.add(id)
      result.push(id)
      for (const child of childrenByParent.get(id) ?? []) queue.push(child)
    }
    return result
  }, [tree, rootId])

  const [name, setName] = useState(root?.name ?? tree?.fileName?.replace(/\.vsp3$/i, '') ?? '')
  const [domain, setDomain] = useState<SaveDomain>(defaultDomain(root?.type))
  const [scope, setScope] = useState<'model' | 'branch'>(selectedBranch.length ? 'branch' : 'model')
  const [description, setDescription] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const saveOffline = async (bytes: Uint8Array<ArrayBuffer>, componentName: string) => {
    const stem = componentName
      .trim()
      .replace(/\.vsp3$/i, '')
      .replace(/[^A-Za-z0-9._-]+/g, '_')
      .replace(/^[._-]+|[._-]+$/g, '') || `component_${Date.now()}`
    const fs = await workspaceEngineFs()
    fs.mkdirTree('/work/_templates')
    const path = checkedWorkspacePath(fs, `/work/_templates/${stem}.vsp3`, { missingLeaf: true })
    fs.writeFile(path, bytes)
    const metadataPath = checkedWorkspacePath(fs, `${path}.component.json`, { missingLeaf: true })
    fs.writeFile(metadataPath, new TextEncoder().encode(JSON.stringify({
      name: componentName,
      domain,
      description: description.trim(),
      scope: 'model',
    }, null, 2)))
    await persistWorkspaceNow().catch(() => {})
    void useWorkspaceFiles.getState().refresh(true)
  }

  const submit = async () => {
    const componentName = name.trim()
    if (!componentName) {
      setError(t('outliner.saveComponentNameRequired'))
      return
    }
    if (!tree?.geoms.length) {
      setError(t('outliner.saveComponentEmpty'))
      return
    }
    const effectiveScope = scope === 'branch' && selectedBranch.length ? 'branch' : 'model'
    if (scope === 'branch' && !selectedBranch.length) {
      setError(t('outliner.saveComponentBranchRequired'))
      return
    }
    setBusy(true)
    setError('')
    let bytes: Uint8Array<ArrayBuffer> | null = null
    try {
      bytes = effectiveScope === 'branch'
        ? await exportBranchBytes(selectedBranch)
        : (await snapshotModel()).bytes
      const projectId = useAgent.getState().projectId
      const body = new FormData()
      body.set('file', new File([bytes], `${componentSlug(componentName)}.vsp3`, { type: 'application/xml' }))
      body.set('name', componentName)
      body.set('domain', domain)
      body.set('description', description.trim())
      body.set('scope', projectId ? 'project' : 'global')
      if (projectId) body.set('project_id', projectId)
      body.set('geom_count', String(effectiveScope === 'branch' ? selectedBranch.length : tree.geoms.length))
      if (root?.name) body.set('source_geom_name', root.name)
      body.set('params_json', JSON.stringify({
        save_scope: effectiveScope,
        ...(effectiveScope === 'branch' ? { geom_ids: selectedBranch } : {}),
      }))
      const controller = new AbortController()
      const timer = setTimeout(() => controller.abort(), 8000)
      try {
        const response = await agentFetch('/api/components/user', { method: 'POST', body, signal: controller.signal })
        if (!response.ok) {
          const text = await response.text().catch(() => '')
          throw Object.assign(new Error(text || `HTTP ${response.status}`), { status: response.status })
        }
      } finally {
        clearTimeout(timer)
      }
      onSaved(componentName)
    } catch (err) {
      if (effectiveScope === 'model' && offlineError(err) && bytes) {
        try {
          await saveOffline(bytes, componentName)
          onSaved(componentName)
        } catch (offlineErr) {
          setError(offlineErr instanceof Error ? offlineErr.message : String(offlineErr))
        }
      } else {
        setError(
          effectiveScope === 'branch' && offlineError(err)
            ? t('outliner.saveComponentBranchOffline')
            : err instanceof Error ? err.message : String(err),
        )
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <form
      className="outliner-save-component"
      data-testid="outliner-save-component-form"
      onSubmit={(event) => {
        event.preventDefault()
        void submit()
      }}
    >
      <div className="outliner-save-component-head">
        <strong>{t('outliner.saveAsComponent')}</strong>
        <button type="button" className="file-act-btn" disabled={busy} aria-label={t('outliner.saveComponentCancel')} onClick={onClose}>✕</button>
      </div>
      <label className="outliner-save-component-field">
        <span>{t('outliner.saveComponentName')}</span>
        <input
          autoFocus
          required
          value={name}
          disabled={busy}
          placeholder={t('outliner.saveComponentNamePlaceholder')}
          onChange={(event) => setName(event.target.value)}
        />
      </label>
      <div className="outliner-save-component-row">
        <label className="outliner-save-component-field">
          <span>{t('outliner.saveComponentDomain')}</span>
          <select value={domain} disabled={busy} onChange={(event) => setDomain(event.target.value as SaveDomain)}>
            {DOMAINS.map((item) => <option key={item.value} value={item.value}>{t(item.labelKey)}</option>)}
          </select>
        </label>
        <label className="outliner-save-component-field">
          <span>{t('outliner.saveComponentScope')}</span>
          <select
            value={selectedBranch.length ? scope : 'model'}
            disabled={busy || !selectedBranch.length}
            onChange={(event) => setScope(event.target.value as 'model' | 'branch')}
          >
            <option value="model">{t('outliner.saveComponentScopeModel')}</option>
            <option value="branch" disabled={!selectedBranch.length}>{t('outliner.saveComponentScopeBranch')}</option>
          </select>
        </label>
      </div>
      <label className="outliner-save-component-field">
        <span>{t('outliner.saveComponentDescription')}</span>
        <textarea
          value={description}
          disabled={busy}
          placeholder={t('outliner.saveComponentDescriptionPlaceholder')}
          onChange={(event) => setDescription(event.target.value)}
        />
      </label>
      {error && <div className="files-banner is-error" role="alert">{error}</div>}
      <div className="outliner-save-component-actions">
        <Button variant="ghost" size="xs" disabled={busy} onClick={onClose}>{t('outliner.saveComponentCancel')}</Button>
        <Button variant="accent" size="xs" type="submit" disabled={busy} data-testid="outliner-save-component-submit">
          {busy ? t('outliner.saveComponentSaving') : t('outliner.saveComponentSubmit')}
        </Button>
      </div>
    </form>
  )
}
