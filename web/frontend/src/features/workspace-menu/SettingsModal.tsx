import { useEffect, useRef, useState } from 'react'
import { useAgent } from '../../agent/store'
import {
  agent3,
  type A3Grant,
  type A3Memory,
  type A3Skill,
  type EmbedderConfig,
  type EmbedderMode,
  type PermissionDomain,
  type PermissionPolicy,
  type PolicyChoice,
  type ProviderCatalogItem,
} from '../../agent/workbench/api3'
import { REASONING_EFFORTS, type ReasoningEffort } from '../../agent/workbench/reasoning'
import { Button } from '../../design-system/primitives'
import { useAgentStore } from '../../domain/agent/agentStore'
import { useUnitStore, type UnitSystem } from '../../domain/units/unitSystem'
import { pickLocale, useLocale, useT, type I18nKey, type Locale } from '../../i18n'
import { useLayoutStore, type KeymapScheme, type ViewportBg } from '../../shell/layoutStore'
import './menu.css'

type SettingsTab = 'local' | 'provider' | 'permissions' | 'knowledge' | 'skills_memory'

const REASONING_LABEL_KEYS: Record<string, I18nKey> = {
  none: 'settings.reasoning.none',
  minimal: 'settings.reasoning.minimal',
  low: 'settings.reasoning.low',
  medium: 'settings.reasoning.medium',
  high: 'settings.reasoning.high',
  xhigh: 'settings.reasoning.xhigh',
}

const GRANT_SCOPE_KEYS: Record<string, I18nKey> = {
  once: 'settings.perm.scopeOnce',
  thread: 'settings.perm.scopeThread',
  project: 'settings.perm.scopeProject',
}

const MEMORY_KIND_KEYS: Record<string, I18nKey> = {
  preference: 'settings.memory.kindPreference',
  decision: 'settings.memory.kindDecision',
  assumption: 'settings.memory.kindAssumption',
  fact: 'settings.memory.kindFact',
}

export function SettingsModal() {
  const open = useLayoutStore((s) => s.settingsOpen)
  const setOpen = useLayoutStore((s) => s.setSettingsOpen)
  const keymap = useLayoutStore((s) => s.keymap)
  const setKeymap = useLayoutStore((s) => s.setKeymap)
  const viewportBg = useLayoutStore((s) => s.viewportBg)
  const setViewportBg = useLayoutStore((s) => s.setViewportBg)
  const resetLayout = useLayoutStore((s) => s.resetLayout)
  const tokenPriceInputPerM = useLayoutStore((s) => s.tokenPriceInputPerM)
  const tokenPriceOutputPerM = useLayoutStore((s) => s.tokenPriceOutputPerM)
  const setTokenPricing = useLayoutStore((s) => s.setTokenPricing)
  const locale = useLocale((s) => s.locale)
  const setLocale = useLocale((s) => s.setLocale)
  const t = useT()
  const unitSystem = useUnitStore((s) => s.system)
  const setProjectUnitSystem = useAgent((s) => s.setProjectUnitSystem)
  const connectAgent = useAgent((s) => s.connect)
  const reasoningEffort = useAgentStore((s) => s.reasoningEffort)
  const setReasoningEffort = useAgentStore((s) => s.setReasoningEffort)
  const projectId = useAgent((s) => s.projectId)
  const connected = useAgent((s) => s.connected)

  const [tab, setTab] = useState<SettingsTab>('local')
  const [status, setStatus] = useState('')
  const [busy, setBusy] = useState(false)

  // Provider & Embedder state
  const [providers, setProviders] = useState<ProviderCatalogItem[]>([])
  const [selectedProvId, setSelectedProvId] = useState('')
  const [provBaseUrl, setProvBaseUrl] = useState('')
  const [provModel, setProvModel] = useState('')
  const [provApiKey, setProvApiKey] = useState('')
  const [embedder, setEmbedder] = useState<EmbedderConfig | null>(null)
  const [embMode, setEmbMode] = useState<EmbedderMode>('lexical')
  const [embBaseUrl, setEmbBaseUrl] = useState('')
  const [embModel, setEmbModel] = useState('')

  // Permissions & Grants state
  const [policy, setPolicy] = useState<PermissionPolicy | null>(null)
  const [grants, setGrants] = useState<A3Grant[]>([])

  // Knowledge state
  const [sources, setSources] = useState<Array<{ id: string; collection: string; path: string; status: string }>>([])
  const [kbQuery, setKbQuery] = useState('')
  const [kbHits, setKbHits] = useState<Array<{ id: string; source_path: string; text: string }>>([])
  const kbFileRef = useRef<HTMLInputElement>(null)

  // Skills & Memory state
  const [skills, setSkills] = useState<A3Skill[]>([])
  const [memories, setMemories] = useState<A3Memory[]>([])
  const [newMemText, setNewMemText] = useState('')
  const skillFileRef = useRef<HTMLInputElement>(null)

  const syncProviderDraft = (item?: ProviderCatalogItem) => {
    if (!item) return
    setSelectedProvId(item.id)
    setProvBaseUrl(item.base_url)
    setProvModel(item.default_model)
    setProvApiKey('')
  }

  const [statusScope, setStatusScope] = useState(`${open}:${connected}:${projectId ?? ''}`)
  const nextScope = `${open}:${connected}:${projectId ?? ''}`
  if (nextScope !== statusScope) {
    setStatusScope(nextScope)
    if (open && connected && status) setStatus('')
  }

  useEffect(() => {
    if (!open || !connected) return
    let active = true
    void agent3
      .providers()
      .then((list) => {
        if (!active) return
        setProviders(list)
        syncProviderDraft(list.find((p) => p.active) ?? list[0])
      })
      .catch(() => {})
    void agent3
      .embedderConfig()
      .then((cfg) => {
        if (!active) return
        setEmbedder(cfg)
        setEmbMode(cfg.mode)
        setEmbBaseUrl(cfg.base_url)
        setEmbModel(cfg.model)
      })
      .catch(() => {})
    if (projectId) {
      void agent3.permissions(projectId).then((p) => active && setPolicy(p)).catch(() => {})
      void agent3.grants(projectId).then((g) => active && setGrants(g)).catch(() => {})
      void agent3.sources(projectId).then((s) => active && setSources(s)).catch(() => {})
      void agent3.skills(projectId).then((s) => active && setSkills(s)).catch(() => {})
      void agent3.memory(projectId).then((m) => active && setMemories(m)).catch(() => {})
    }
    return () => {
      active = false
    }
  }, [open, connected, projectId])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, setOpen])

  if (!open) return null

  const activeProv = providers.find((p) => p.id === selectedProvId)

  const saveAndActivateProvider = async () => {
    if (!activeProv) return
    setBusy(true)
    try {
      const updated = await agent3.saveNamedProvider(activeProv.id, {
        name: activeProv.name,
        kind: activeProv.kind,
        base_url: provBaseUrl.trim(),
        default_model: provModel.trim(),
        enabled: true,
        activate: true,
        ...(provApiKey.trim() ? { api_key: provApiKey.trim() } : {}),
      })
      setProviders((list) =>
        list.map((p) => (p.id === updated.id ? updated : { ...p, active: false })),
      )
      setProvApiKey('')
      setStatus(t('settings.providerSaved', { name: updated.name, model: updated.default_model }))
    } catch (err) {
      setStatus(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const fetchProviderModels = async () => {
    if (!activeProv) return
    setBusy(true)
    try {
      const res = await agent3.fetchModels({
        provider_id: activeProv.id,
        base_url: provBaseUrl.trim() || undefined,
        api_key: provApiKey.trim() || undefined,
      })
      setProviders((list) =>
        list.map((p) => (p.id === activeProv.id ? { ...p, models: res.models } : p)),
      )
      setStatus(t('settings.modelsFetched', { count: res.models.length }))
    } catch (err) {
      setStatus(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const testActiveProvider = async () => {
    setBusy(true)
    setStatus(t('settings.testingProvider'))
    try {
      const res = await agent3.testProvider({
        provider_id: selectedProvId || undefined,
        base_url: provBaseUrl.trim() || undefined,
        model: provModel.trim() || undefined,
        api_key: provApiKey.trim() || undefined,
        reasoning_effort: reasoningEffort,
      })
      setStatus(t('settings.providerConnected', { model: res.model, ms: res.latency_ms }))
    } catch (err) {
      setStatus(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const saveEmbedder = async () => {
    setBusy(true)
    try {
      const saved = await agent3.saveEmbedder({
        mode: embMode,
        base_url: embBaseUrl.trim(),
        model: embModel.trim(),
      })
      setEmbedder(saved)
      setStatus(t('settings.embedderSaved', { mode: saved.mode }))
    } catch (err) {
      setStatus(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const updatePolicy = async (domain: PermissionDomain, value: PolicyChoice) => {
    if (!policy || domain === 'readonly_compute') return
    setBusy(true)
    try {
      const saved = await agent3.savePermissions({
        project_id: policy.project_id,
        readonly_compute: 'allow',
        isolated_modeling: domain === 'isolated_modeling' ? (value === 'deny' ? 'ask' : value) : policy.isolated_modeling,
        workspace_write: domain === 'workspace_write' ? value : policy.workspace_write,
        live_model_edit: domain === 'live_model_edit' ? value : policy.live_model_edit,
      })
      setPolicy(saved)
      setStatus(t('settings.policySaved'))
    } catch (err) {
      setStatus(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const runKnowledgeSearch = async () => {
    if (!projectId || !kbQuery.trim()) return
    setBusy(true)
    try {
      const res = await agent3.search(projectId, kbQuery.trim())
      setKbHits(res.results.slice(0, 5))
      setStatus(t('settings.kbMatches', { count: res.results.length }))
    } catch (err) {
      setStatus(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="studio-modal-backdrop" onPointerDown={() => setOpen(false)}>
      <div
        className="studio-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t('studio.settings.title')}
        data-testid="settings-modal"
        onPointerDown={(e) => e.stopPropagation()}
      >
        <div className="studio-modal-head">
          <h2>{t('studio.settings.title')}</h2>
          <Button variant="ghost" size="xs" iconOnly aria-label={t('window.close')} onClick={() => setOpen(false)}>
            ✕
          </Button>
        </div>

        <div className="studio-modal-tabs" role="tablist">
          {(
            [
              ['local', t('studio.settings.tab.local')],
              ['provider', t('studio.settings.tab.provider')],
              ['permissions', t('studio.settings.tab.permissions')],
              ['knowledge', t('studio.settings.tab.knowledge')],
              ['skills_memory', t('studio.settings.tab.skills')],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={tab === id}
              data-testid={`settings-tab-${id}`}
              className={`studio-modal-tab${tab === id ? ' is-active' : ''}`}
              onClick={() => setTab(id)}
            >
              {label}
            </button>
          ))}
        </div>

        <div className="studio-modal-body">
          {tab === 'local' ? (
            <div data-testid="settings-local-panel" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div className="settings-row">
                <div className="settings-row-info">
                  <span className="settings-row-title">{t('settings.lang.title')}</span>
                  <span className="settings-row-sub">{t('settings.lang.sub')}</span>
                </div>
                <select
                  className="settings-select"
                  data-testid="settings-locale-select"
                  value={locale}
                  onChange={(e) => setLocale(e.target.value as Locale)}
                >
                  <option value="zh">{t('settings.lang.zh')}</option>
                  <option value="en">{t('settings.lang.en')}</option>
                </select>
              </div>

              <div className="settings-row">
                <div className="settings-row-info">
                  <span className="settings-row-title">{t('settings.units.title')}</span>
                  <span className="settings-row-sub">{t('settings.units.sub')}</span>
                </div>
                <select
                  className="settings-select"
                  data-testid="settings-unit-select"
                  value={unitSystem}
                  onChange={(e) => void setProjectUnitSystem(e.target.value as UnitSystem)}
                >
                  <option value="si">SI (m, kg, m/s, Pa)</option>
                  <option value="imperial">Imperial (ft, lb, kt, psf)</option>
                </select>
              </div>

              <div className="settings-row">
                <div className="settings-row-info">
                  <span className="settings-row-title">{t('studio.keymap.label')}</span>
                  <span className="settings-row-sub">{t('settings.keymap.sub')}</span>
                </div>
                <select
                  className="settings-select"
                  data-testid="settings-keymap-select"
                  value={keymap}
                  onChange={(e) => setKeymap(e.target.value as KeymapScheme)}
                >
                  <option value="studio">{t('studio.keymap.studio')}</option>
                  <option value="openvsp">{t('studio.keymap.openvsp')}</option>
                  <option value="blender">{t('studio.keymap.blender')}</option>
                </select>
              </div>

              <div className="settings-row">
                <div className="settings-row-info">
                  <span className="settings-row-title">{t('settings.backdrop.title')}</span>
                  <span className="settings-row-sub">{t('settings.backdrop.sub')}</span>
                </div>
                <select
                  className="settings-select"
                  data-testid="settings-backdrop-select"
                  value={viewportBg}
                  onChange={(e) => setViewportBg(e.target.value as ViewportBg)}
                >
                  <option value="dark">{t('settings.backdrop.dark')}</option>
                  <option value="studio">{t('settings.backdrop.studio')}</option>
                  <option value="paper">{t('settings.backdrop.paper')}</option>
                </select>
              </div>

              <div className="settings-card">
                <span className="settings-row-title">{t('settings.pricing.title')}</span>
                <span className="settings-row-sub">
                  {t('settings.pricing.sub')}
                </span>
                <div className="settings-grid">
                  <label className="settings-field">
                    <span>{t('settings.pricing.input')}</span>
                    <input
                      className="settings-input"
                      type="number"
                      step="0.1"
                      min="0"
                      data-testid="settings-price-in"
                      value={tokenPriceInputPerM}
                      onChange={(e) => setTokenPricing(Number(e.target.value) || 0, tokenPriceOutputPerM)}
                    />
                  </label>
                  <label className="settings-field">
                    <span>{t('settings.pricing.output')}</span>
                    <input
                      className="settings-input"
                      type="number"
                      step="0.1"
                      min="0"
                      data-testid="settings-price-out"
                      value={tokenPriceOutputPerM}
                      onChange={(e) => setTokenPricing(tokenPriceInputPerM, Number(e.target.value) || 0)}
                    />
                  </label>
                </div>
              </div>

              <div className="settings-row">
                <div className="settings-row-info">
                  <span className="settings-row-title">{t('settings.layout.title')}</span>
                  <span className="settings-row-sub">{t('settings.layout.sub')}</span>
                </div>
                <Button variant="ghost" size="xs" data-testid="settings-reset-layout" onClick={resetLayout}>
                  {t('settings.layout.resetBtn')}
                </Button>
              </div>
            </div>
          ) : !connected ? (
            <div className="settings-status" data-testid="settings-backend-offline">
              <div style={{ marginBottom: 8 }}>
                {t('settings.offlineNotice')}
              </div>
              <Button variant="subtle" size="xs" onClick={() => void connectAgent()}>
                {t('studio.reconnect')}
              </Button>
            </div>
          ) : tab === 'provider' ? (
            <>
              <div className="settings-row">
                <div className="settings-row-info">
                  <span className="settings-row-title">{t('settings.reasoning.title')}</span>
                  <span className="settings-row-sub">
                    {t('settings.reasoning.sub')}
                  </span>
                </div>
                <select
                  className="settings-select"
                  value={reasoningEffort}
                  onChange={(e) => setReasoningEffort(e.target.value as ReasoningEffort)}
                >
                  {REASONING_EFFORTS.map((e) => (
                    <option key={e} value={e}>
                      {REASONING_LABEL_KEYS[e] ? t(REASONING_LABEL_KEYS[e]) : e}
                    </option>
                  ))}
                </select>
              </div>

              {providers.length > 0 && (
                <div className="settings-card">
                  <div className="settings-inline" style={{ justifyContent: 'space-between' }}>
                    <span className="settings-row-title">{t('settings.provider.title')}</span>
                    <select
                      className="settings-select"
                      value={selectedProvId}
                      onChange={(e) => syncProviderDraft(providers.find((p) => p.id === e.target.value))}
                    >
                      {providers.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name}{p.active ? t('settings.provider.activeSuffix') : ''}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="settings-grid">
                    <label className="settings-field">
                      <span>{t('settings.provider.baseUrl')}</span>
                      <input className="settings-input" value={provBaseUrl} onChange={(e) => setProvBaseUrl(e.target.value)} />
                    </label>
                    <label className="settings-field">
                      <span>{t('settings.provider.defaultModel')}</span>
                      <input
                        className="settings-input"
                        list="studio-provider-models"
                        value={provModel}
                        onChange={(e) => setProvModel(e.target.value)}
                      />
                      <datalist id="studio-provider-models">
                        {(activeProv?.models ?? []).map((m) => (
                          <option key={m.id} value={m.id}>{m.label}</option>
                        ))}
                      </datalist>
                    </label>
                  </div>

                  <label className="settings-field">
                    <span>
                      {t('settings.provider.apiKey')}{' '}
                      {activeProv?.key_present ? `(${activeProv.key_hint || t('settings.provider.configured')})` : ''}
                    </span>
                    <input
                      className="settings-input"
                      type="password"
                      value={provApiKey}
                      onChange={(e) => setProvApiKey(e.target.value)}
                      placeholder={t('settings.provider.apiKeyPlaceholder')}
                    />
                  </label>

                  <div className="settings-inline" style={{ justifyContent: 'flex-end' }}>
                    <Button variant="ghost" size="xs" disabled={busy} onClick={() => void fetchProviderModels()}>
                      {t('settings.provider.fetchModels')}
                    </Button>
                    <Button variant="subtle" size="xs" disabled={busy} onClick={() => void testActiveProvider()}>
                      {t('settings.provider.test')}
                    </Button>
                    <Button variant="primary" size="xs" disabled={busy} onClick={() => void saveAndActivateProvider()}>
                      {t('settings.provider.saveActivate')}
                    </Button>
                  </div>
                </div>
              )}

              {embedder && (
                <div className="settings-card">
                  <span className="settings-row-title">{t('settings.embedder.title')}</span>
                  <div className="settings-grid">
                    <label className="settings-field">
                      <span>{t('settings.embedder.mode')}</span>
                      <select className="settings-select" value={embMode} onChange={(e) => setEmbMode(e.target.value as EmbedderMode)}>
                        <option value="lexical">{t('settings.embedder.lexical')}</option>
                        <option value="openai_compat">{t('settings.embedder.openaiCompat')}</option>
                        <option value="ollama">{t('settings.embedder.ollama')}</option>
                      </select>
                    </label>
                    <label className="settings-field">
                      <span>{t('settings.embedder.model')}</span>
                      <input className="settings-input" value={embModel} onChange={(e) => setEmbModel(e.target.value)} />
                    </label>
                  </div>
                  {embMode !== 'lexical' && (
                    <label className="settings-field">
                      <span>{t('settings.provider.baseUrl')}</span>
                      <input className="settings-input" value={embBaseUrl} onChange={(e) => setEmbBaseUrl(e.target.value)} />
                    </label>
                  )}
                  <div className="settings-inline" style={{ justifyContent: 'flex-end' }}>
                    <Button variant="subtle" size="xs" disabled={busy} onClick={() => void saveEmbedder()}>
                      {t('settings.embedder.save')}
                    </Button>
                  </div>
                </div>
              )}
            </>
          ) : tab === 'permissions' ? (
            <>
              {policy ? (
                (['isolated_modeling', 'workspace_write', 'live_model_edit'] as const).map((domain) => (
                  <div key={domain} className="settings-row">
                    <div className="settings-row-info">
                      <span className="settings-row-title">
                        {pickLocale(policy.domains[domain], locale) || domain}
                      </span>
                      <span className="settings-row-sub">
                        {(policy.domains[domain]?.capabilities?.[locale] ?? []).join(' · ')}
                      </span>
                    </div>
                    <select
                      className="settings-select"
                      disabled={busy}
                      value={policy[domain]}
                      onChange={(e) => void updatePolicy(domain, e.target.value as PolicyChoice)}
                    >
                      <option value="allow">{t('settings.perm.allow')}</option>
                      <option value="ask">{t('settings.perm.ask')}</option>
                      {domain !== 'isolated_modeling' && <option value="deny">{t('settings.perm.deny')}</option>}
                    </select>
                  </div>
                ))
              ) : (
                <div className="settings-status">{t('settings.perm.loading')}</div>
              )}

              {grants.length > 0 && (
                <div className="settings-card">
                  <span className="settings-row-title">{t('settings.perm.grantsTitle', { count: grants.length })}</span>
                  <div className="settings-list">
                    {grants.map((g) => (
                      <div key={g.id} className="settings-list-item">
                        <span>
                          {g.tool} · {GRANT_SCOPE_KEYS[g.scope] ? t(GRANT_SCOPE_KEYS[g.scope]) : g.scope}
                        </span>
                        <Button
                          variant="ghost"
                          size="xs"
                          onClick={() =>
                            void agent3.revokeGrant(g.id).then(() =>
                              setGrants((list) => list.filter((x) => x.id !== g.id)),
                            )
                          }
                        >
                          {t('settings.perm.revoke')}
                        </Button>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </>
          ) : tab === 'knowledge' ? (
            <>
              <div className="settings-inline">
                <input
                  className="settings-input"
                  style={{ flex: 1 }}
                  value={kbQuery}
                  onChange={(e) => setKbQuery(e.target.value)}
                  placeholder={t('settings.kb.placeholder')}
                  onKeyDown={(e) => e.key === 'Enter' && void runKnowledgeSearch()}
                />
                <Button variant="subtle" size="xs" disabled={busy} onClick={() => void runKnowledgeSearch()}>
                  {t('settings.kb.search')}
                </Button>
                <Button variant="primary" size="xs" disabled={busy || !projectId} onClick={() => kbFileRef.current?.click()}>
                  {t('settings.kb.upload')}
                </Button>
                <Button
                  variant="ghost"
                  size="xs"
                  disabled={busy || !projectId}
                  onClick={() =>
                    projectId &&
                    void agent3.reindex(projectId).then((r) => setStatus(t('settings.kb.reindexed', { chunks: r.chunks })))
                  }
                >
                  {t('settings.kb.reindex')}
                </Button>
                <input
                  ref={kbFileRef}
                  type="file"
                  hidden
                  onChange={(e) => {
                    const file = e.target.files?.[0]
                    if (file && projectId) {
                      setBusy(true)
                      void agent3
                        .uploadKnowledge(projectId, file)
                        .then(() => agent3.sources(projectId))
                        .then((list) => {
                          setSources(list)
                          setStatus(t('settings.kb.uploaded', { name: file.name }))
                        })
                        .catch((err) => setStatus(err instanceof Error ? err.message : String(err)))
                        .finally(() => setBusy(false))
                    }
                    e.target.value = ''
                  }}
                />
              </div>

              {kbHits.length > 0 && (
                <div className="settings-list">
                  {kbHits.map((hit) => (
                    <div key={hit.id} className="settings-list-item" style={{ flexDirection: 'column', alignItems: 'flex-start' }}>
                      <strong>{hit.source_path}</strong>
                      <span>{hit.text.slice(0, 180)}</span>
                    </div>
                  ))}
                </div>
              )}

              <div className="settings-card">
                <span className="settings-row-title">{t('settings.kb.sourcesTitle', { count: sources.length })}</span>
                <div className="settings-list">
                  {sources.length === 0 ? (
                    <span className="settings-row-sub">{t('settings.kb.empty')}</span>
                  ) : (
                    sources.map((src) => (
                      <div key={src.id} className="settings-list-item">
                        <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                          {src.path} ({src.collection})
                        </span>
                        <Button
                          variant="ghost"
                          size="xs"
                          onClick={() =>
                            void agent3.removeSource(src.id).then(() =>
                              setSources((list) => list.filter((s) => s.id !== src.id)),
                            )
                          }
                        >
                          {t('settings.kb.remove')}
                        </Button>
                      </div>
                    ))
                  )}
                </div>
              </div>
            </>
          ) : (
            <>
              <div className="settings-card">
                <div className="settings-inline" style={{ justifyContent: 'space-between' }}>
                  <span className="settings-row-title">{t('settings.skills.title', { count: skills.length })}</span>
                  <Button variant="subtle" size="xs" disabled={busy || !projectId} onClick={() => skillFileRef.current?.click()}>
                    {t('settings.skills.upload')}
                  </Button>
                  <input
                    ref={skillFileRef}
                    type="file"
                    hidden
                    onChange={(e) => {
                      const file = e.target.files?.[0]
                      if (file && projectId) {
                        setBusy(true)
                        void agent3
                          .uploadSkill(projectId, file)
                          .then(() => agent3.skills(projectId))
                          .then((list) => {
                            setSkills(list)
                            setStatus(t('settings.skills.installed', { name: file.name }))
                          })
                          .catch((err) => setStatus(err instanceof Error ? err.message : String(err)))
                          .finally(() => setBusy(false))
                      }
                      e.target.value = ''
                    }}
                  />
                </div>
                <div className="settings-list">
                  {skills.length === 0 ? (
                    <span className="settings-row-sub">{t('settings.skills.empty')}</span>
                  ) : (
                    skills.map((sk) => (
                      <div key={sk.id} className="settings-list-item">
                        <div className="settings-row-info">
                          <span>{sk.name} {sk.builtin ? t('settings.skills.builtin') : ''}</span>
                          {sk.description && <span className="settings-row-sub">{sk.description}</span>}
                        </div>
                        <Button
                          variant={sk.enabled ? 'accent' : 'ghost'}
                          size="xs"
                          onClick={() =>
                            projectId &&
                            void agent3.toggleSkill(projectId, sk.id, !sk.enabled).then((updated) =>
                              setSkills((list) => list.map((x) => (x.id === updated.id ? updated : x))),
                            )
                          }
                        >
                          {sk.enabled ? t('settings.skills.enabled') : t('settings.skills.disabled')}
                        </Button>
                      </div>
                    ))
                  )}
                </div>
              </div>

              <div className="settings-card">
                <span className="settings-row-title">{t('settings.memory.title', { count: memories.length })}</span>
                <div className="settings-inline">
                  <input
                    className="settings-input"
                    style={{ flex: 1 }}
                    value={newMemText}
                    onChange={(e) => setNewMemText(e.target.value)}
                    placeholder={t('settings.memory.placeholder')}
                  />
                  <Button
                    variant="primary"
                    size="xs"
                    disabled={!projectId || !newMemText.trim()}
                    onClick={() => {
                      if (!projectId || !newMemText.trim()) return
                      const text = newMemText.trim()
                      setNewMemText('')
                      void agent3.addMemory(projectId, 'decision', text).then(() =>
                        agent3.memory(projectId).then(setMemories),
                      )
                    }}
                  >
                    {t('settings.memory.add')}
                  </Button>
                </div>
                <div className="settings-list">
                  {memories.length === 0 ? (
                    <span className="settings-row-sub">{t('settings.memory.empty')}</span>
                  ) : (
                    memories.map((m) => (
                      <div key={m.id} className="settings-list-item">
                        <span>
                          [{MEMORY_KIND_KEYS[m.kind] ? t(MEMORY_KIND_KEYS[m.kind]) : m.kind}] {m.text}
                        </span>
                        <div className="settings-inline">
                          {m.status === 'proposed' && (
                            <Button
                              variant="accent"
                              size="xs"
                              onClick={() =>
                                void agent3.decideMemory(m.id, true).then(() =>
                                  setMemories((list) => list.map((x) => (x.id === m.id ? { ...x, status: 'approved' } : x))),
                                )
                              }
                            >
                              {t('settings.memory.approve')}
                            </Button>
                          )}
                          <Button
                            variant="ghost"
                            size="xs"
                            onClick={() =>
                              void agent3.forgetMemory(m.id).then(() =>
                                setMemories((list) => list.filter((x) => x.id !== m.id)),
                              )
                            }
                          >
                            {t('settings.memory.forget')}
                          </Button>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </div>
            </>
          )}

          {status && <div className="settings-status">{status}</div>}
        </div>
      </div>
    </div>
  )
}
