/**
 * Master-Detail Intranet OpenAI-Compatible Model Provider Settings Pane.
 * - Left rail: gateway list + `+ 新增网关` + delete (with unsaved-change guard).
 * - Right top: compact connection form + collapsible Advanced + decoupled `保存网关`.
 * - Right bottom: compact 5-column model table (`启用 | 模型 | 上下文 | 测试 | 操作`)
 *   with click-to-expand per-model detail panel and 5-outcome streaming probe diagnostics.
 */
import { useEffect, useRef, useState } from 'react'
import {
  agent3,
  type CatalogModel,
  type EmbedderConfig,
  type EmbedderMode,
  type ModelTestResult,
  type ProviderCatalogItem,
  type ProviderThinkingProtocol,
  type ProviderVisionMode,
} from '../../agent/workbench/api3'
import { AgentHttpError } from '../../agent/httpClient'
import { CONTEXT_WINDOW_PRESETS, formatContextWindow } from '../../agent/workbench/reasoning'
import { Button } from '../../design-system/primitives'
import { useAgentStore } from '../../domain/agent/agentStore'
import { useT } from '../../i18n'
import { randomUuid } from '../../lib/crypto'

interface ProviderSettingsPaneProps {
  busy: boolean
  setBusy: (busy: boolean) => void
  setStatus: (msg: string) => void
}

interface ModelProbeState {
  running?: boolean
  result?: ModelTestResult
  errorCode?: string
  errorMessage?: string
}

interface DraftModelRow extends CatalogModel {
  _rowKey: string
}

let draftRowCounter = 1

function nextDraftRowKey(): string {
  draftRowCounter += 1
  return `mrow_${draftRowCounter}`
}

function formatHeadersText(headers: Record<string, string> | undefined): string {
  return Object.entries(headers ?? {})
    .map(([key, value]) => `${key}: ${value}`)
    .join('\n')
}

function parseHeadersText(text: string): { headers: Record<string, string>; invalidLine: string | null } {
  const headers: Record<string, string> = {}
  for (const rawLine of text.split('\n')) {
    const line = rawLine.trim()
    if (!line) continue
    const sep = line.indexOf(':')
    if (sep <= 0) return { headers: {}, invalidLine: line }
    const key = line.slice(0, sep).trim()
    const value = line.slice(sep + 1).trim()
    if (!key) return { headers: {}, invalidLine: line }
    headers[key] = value
  }
  return { headers, invalidLine: null }
}

function makeGatewayId(existing: ProviderCatalogItem[]): string {
  const used = new Set(existing.map((p) => p.id))
  for (let attempt = 0; attempt < 16; attempt++) {
    const candidate = `gw_${randomUuid().replace(/-/g, '').slice(0, 12)}`
    if (!used.has(candidate)) return candidate
  }
  return `gw_${Date.now().toString(36)}`
}

function normalizeDraftModel(m: CatalogModel): CatalogModel {
  return {
    id: m.id.trim(),
    label: (m.label || m.id).trim(),
    context_window: typeof m.context_window === 'number' && m.context_window >= 8192 ? Math.round(m.context_window) : 131_072,
    max_output_tokens: m.max_output_tokens ?? null,
    capabilities: Array.isArray(m.capabilities) ? m.capabilities : [],
    vision: m.vision ?? 'auto',
    enabled: m.enabled !== false,
    context_window_manual: Boolean(m.context_window_manual),
    supported_reasoning_efforts: m.supported_reasoning_efforts,
  }
}

function toDraftRow(m: CatalogModel, existingKey?: string): DraftModelRow {
  return {
    ...normalizeDraftModel(m),
    _rowKey: existingKey ?? nextDraftRowKey(),
  }
}

export function ProviderSettingsPane({ busy, setBusy, setStatus }: ProviderSettingsPaneProps) {
  const t = useT()
  const loadStoreProviders = useAgentStore((s) => s.loadProviders)
  const activeThreadId = useAgentStore((s) => s.activeThreadId)
  const threads = useAgentStore((s) => s.threads)
  const runActive = useAgentStore((s) => s.runActive)
  const updateThreadModel = useAgentStore((s) => s.updateThreadModel)
  const activeThread = threads.find((item) => item.id === activeThreadId) ?? null

  const [providers, setProviders] = useState<ProviderCatalogItem[]>([])
  const [selectedId, setSelectedId] = useState('')
  const [isCreating, setIsCreating] = useState(false)
  const [dirty, setDirty] = useState(false)

  const [name, setName] = useState('')
  const [baseUrl, setBaseUrl] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [clearKey, setClearKey] = useState(false)
  const [skipTls, setSkipTls] = useState(false)
  const [timeoutS, setTimeoutS] = useState('')
  const [protocol, setProtocol] = useState<ProviderThinkingProtocol>('auto')
  const [headersText, setHeadersText] = useState('')
  const [models, setModels] = useState<DraftModelRow[]>([])
  const [modelFilter, setModelFilter] = useState('')
  const [expandedModelKey, setExpandedModelKey] = useState<string | null>(null)
  const [probes, setProbes] = useState<Record<string, ModelProbeState>>({})
  const [expandedDiagKey, setExpandedDiagKey] = useState<string | null>(null)
  const probeEpochRef = useRef(0)
  const activeGatewayRef = useRef('')

  // Embedder state (collapsed at bottom)
  const [embedder, setEmbedder] = useState<EmbedderConfig | null>(null)
  const [embMode, setEmbMode] = useState<EmbedderMode>('lexical')
  const [embBaseUrl, setEmbBaseUrl] = useState('')
  const [embModel, setEmbModel] = useState('')

  const loadGatewayIntoDraft = (item: ProviderCatalogItem) => {
    probeEpochRef.current += 1
    activeGatewayRef.current = item.id
    setIsCreating(false)
    setSelectedId(item.id)
    setName(item.name)
    setBaseUrl(item.base_url)
    setApiKey('')
    setClearKey(false)
    setSkipTls(item.verify_tls === false)
    setTimeoutS(item.timeout_s != null ? String(item.timeout_s) : '')
    setProtocol(item.thinking_protocol ?? 'auto')
    setHeadersText(formatHeadersText(item.extra_headers))
    setModels((item.models ?? []).map((m) => toDraftRow(m)))
    setExpandedModelKey(null)
    setProbes({})
    setExpandedDiagKey(null)
    setDirty(false)
  }

  const openBlankGatewayForm = (existingList: ProviderCatalogItem[]) => {
    const freshId = makeGatewayId(existingList)
    probeEpochRef.current += 1
    activeGatewayRef.current = freshId
    setIsCreating(true)
    setSelectedId(freshId)
    setName('')
    setBaseUrl('')
    setApiKey('')
    setClearKey(false)
    setSkipTls(false)
    setTimeoutS('180')
    setProtocol('auto')
    setHeadersText('')
    setModels([])
    setExpandedModelKey(null)
    setProbes({})
    setExpandedDiagKey(null)
    setDirty(false)
  }

  useEffect(() => {
    let alive = true
    void agent3
      .providers()
      .then((list) => {
        if (!alive) return
        setProviders(list)
        const target = list.find((p) => p.active) ?? list[0]
        if (target) {
          loadGatewayIntoDraft(target)
        } else {
          openBlankGatewayForm(list)
        }
      })
      .catch(() => {})
    void agent3
      .embedderConfig()
      .then((cfg) => {
        if (!alive) return
        setEmbedder(cfg)
        setEmbMode(cfg.mode)
        setEmbBaseUrl(cfg.base_url)
        setEmbModel(cfg.model)
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [])

  const activeProvider = providers.find((p) => p.id === selectedId)
  const isFixed = Boolean(activeProvider?.fixed)

  const invalidateAllProbes = () => {
    probeEpochRef.current += 1
    setProbes({})
    setExpandedDiagKey(null)
  }

  const confirmDiscardIfDirty = (): boolean => {
    if (!dirty) return true
    return window.confirm(t('settings.provider.unsavedConfirm'))
  }

  const selectGateway = (item: ProviderCatalogItem) => {
    if (item.id === selectedId && !isCreating) return
    if (!confirmDiscardIfDirty()) return
    loadGatewayIntoDraft(item)
  }

  const startNewGateway = () => {
    if (isFixed) return
    if (!confirmDiscardIfDirty()) return
    openBlankGatewayForm(providers)
  }

  const parseDraftTimeout = (): number | null => {
    const trimmed = timeoutS.trim()
    if (!trimmed) return null
    const val = Number(trimmed)
    return Number.isFinite(val) && val >= 5 ? val : null
  }

  const persistCurrentGateway = async (): Promise<ProviderCatalogItem | null> => {
    const targetId = selectedId.trim()
    if (!targetId) return null
    if (!baseUrl.trim()) {
      setStatus(t('settings.provider.urlRequired'))
      return null
    }
    const parsedHeaders = parseHeadersText(headersText)
    if (parsedHeaders.invalidLine) {
      setStatus(t('settings.provider.invalidHeader', { line: parsedHeaders.invalidLine }))
      return null
    }
    const cleanModels = models
      .map(normalizeDraftModel)
      .filter((m) => m.id.length > 0)
    const preferredDefault =
      activeProvider?.default_model && cleanModels.some((m) => m.id === activeProvider.default_model)
        ? activeProvider.default_model
        : cleanModels.find((m) => m.enabled !== false)?.id ?? cleanModels[0]?.id ?? ''

    setBusy(true)
    try {
      const updated = await agent3.saveNamedProvider(targetId, {
        name: name.trim() || activeProvider?.name || targetId,
        kind: activeProvider?.kind ?? 'openai_compat',
        base_url: baseUrl.trim(),
        default_model: preferredDefault,
        enabled: true,
        activate: false,
        verify_tls: !skipTls,
        timeout_s: parseDraftTimeout(),
        extra_headers: parsedHeaders.headers,
        thinking_protocol: protocol,
        models: cleanModels,
        ...(clearKey
          ? { clear_api_key: true }
          : apiKey.trim()
            ? { api_key: apiKey.trim() }
            : {}),
      })
      setProviders((list) => {
        const exists = list.some((p) => p.id === updated.id)
        return exists ? list.map((p) => (p.id === updated.id ? updated : p)) : [updated, ...list]
      })
      loadGatewayIntoDraft(updated)
      void loadStoreProviders()
      setStatus(t('settings.providerSaved', { name: updated.name }))
      return updated
    } catch (err) {
      setStatus(err instanceof Error ? err.message : String(err))
      return null
    } finally {
      setBusy(false)
    }
  }

  const deleteCurrentGateway = async () => {
    if (!activeProvider || isFixed) return
    if (activeProvider.active && providers.length > 1) {
      setStatus(t('settings.provider.cannotDeleteActive'))
      return
    }
    setBusy(true)
    try {
      await agent3.deleteNamedProvider(activeProvider.id)
      const remaining = providers.filter((p) => p.id !== activeProvider.id)
      setProviders(remaining)
      const next = remaining.find((p) => p.active) ?? remaining[0]
      if (next) loadGatewayIntoDraft(next)
      else openBlankGatewayForm(remaining)
      void loadStoreProviders()
      setStatus(t('settings.provider.deleted', { name: activeProvider.name }))
    } catch (err) {
      setStatus(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const fetchGatewayModels = async () => {
    if (!baseUrl.trim()) {
      setStatus(t('settings.provider.urlRequired'))
      return
    }
    const parsedHeaders = parseHeadersText(headersText)
    if (parsedHeaders.invalidLine) {
      setStatus(t('settings.provider.invalidHeader', { line: parsedHeaders.invalidLine }))
      return
    }
    setBusy(true)
    try {
      const res = await agent3.fetchModels({
        provider_id: isCreating ? undefined : selectedId || undefined,
        base_url: baseUrl.trim(),
        api_key: apiKey.trim() || undefined,
        clear_api_key: clearKey || undefined,
        verify_tls: !skipTls,
        extra_headers: parsedHeaders.headers,
      })
      // Merge into current unsaved draft while preserving any edited model fields & stable row keys.
      const existingById = new Map(models.map((m) => [m.id, m]))
      const merged: DraftModelRow[] = []
      const seen = new Set<string>()
      for (const raw of res.models) {
        const norm = normalizeDraftModel(raw)
        if (!norm.id || seen.has(norm.id)) continue
        seen.add(norm.id)
        const prev = existingById.get(norm.id)
        if (prev) {
          merged.push({
            ...prev,
            context_window:
              prev.context_window_manual || prev.context_window !== 131_072
                ? prev.context_window
                : norm.context_window,
            supported_reasoning_efforts: norm.supported_reasoning_efforts,
          })
        } else {
          merged.push(toDraftRow(norm))
        }
      }
      for (const prev of models) {
        if (prev.id && !seen.has(prev.id)) merged.push(prev)
      }
      setModels(merged)
      setDirty(true)
      setStatus(t('settings.modelsFetched', { count: res.fetched_count ?? res.models.length }))
    } catch (err) {
      setStatus(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const addManualModel = () => {
    const next: DraftModelRow = {
      _rowKey: nextDraftRowKey(),
      id: '',
      label: '',
      context_window: 131_072,
      max_output_tokens: null,
      capabilities: ['chat', 'tools'],
      vision: 'auto',
      enabled: true,
      context_window_manual: false,
    }
    setModels((prev) => [next, ...prev])
    setExpandedModelKey(next._rowKey)
    setDirty(true)
  }

  const updateModelAt = (idx: number, patch: Partial<CatalogModel>, invalidateProbe = false) => {
    const target = models[idx]
    if (!target) return
    if (invalidateProbe) {
      probeEpochRef.current += 1
      setProbes((p) => {
        if (!(target._rowKey in p)) return p
        const copy = { ...p }
        delete copy[target._rowKey]
        return copy
      })
      setExpandedDiagKey((cur) => (cur === target._rowKey ? null : cur))
    }
    setModels((prev) => prev.map((item, i) => (i === idx ? { ...item, ...patch } : item)))
    setDirty(true)
  }

  const removeModelAt = (idx: number) => {
    const target = models[idx]
    setModels((prev) => prev.filter((_, i) => i !== idx))
    if (target) {
      setExpandedModelKey((cur) => (cur === target._rowKey ? null : cur))
      setExpandedDiagKey((cur) => (cur === target._rowKey ? null : cur))
      setProbes((p) => {
        if (!(target._rowKey in p)) return p
        const copy = { ...p }
        delete copy[target._rowKey]
        return copy
      })
    }
    setDirty(true)
  }

  const testModel = async (model: DraftModelRow) => {
    const mid = model.id.trim()
    if (!mid) return
    const parsedHeaders = parseHeadersText(headersText)
    if (parsedHeaders.invalidLine) {
      setStatus(t('settings.provider.invalidHeader', { line: parsedHeaders.invalidLine }))
      return
    }
    const rowKey = model._rowKey
    const reqEpoch = probeEpochRef.current
    const reqGateway = activeGatewayRef.current
    setProbes((prev) => ({ ...prev, [rowKey]: { running: true } }))
    try {
      const res = await agent3.testProvider({
        provider_id: isCreating ? undefined : selectedId || undefined,
        base_url: baseUrl.trim() || undefined,
        model: mid,
        api_key: apiKey.trim() || undefined,
        clear_api_key: clearKey || undefined,
        verify_tls: !skipTls,
        timeout_s: parseDraftTimeout(),
        extra_headers: parsedHeaders.headers,
        thinking_protocol: protocol,
      })
      if (probeEpochRef.current !== reqEpoch || activeGatewayRef.current !== reqGateway) return
      setProbes((prev) => ({ ...prev, [rowKey]: { running: false, result: res } }))
    } catch (err) {
      if (probeEpochRef.current !== reqEpoch || activeGatewayRef.current !== reqGateway) return
      let errorCode = 'PROVIDER_TEST_FAILED'
      let errorMessage = err instanceof Error ? err.message : String(err)
      if (err instanceof AgentHttpError) {
        const det = err.detail
        if (det && typeof det === 'object' && 'code' in det && typeof (det as { code?: unknown }).code === 'string') {
          errorCode = (det as { code: string }).code
        } else if (err.status === 401 || err.status === 403) {
          errorCode = 'HTTP_401'
        }
        errorMessage = err.message
      }
      setProbes((prev) => ({ ...prev, [rowKey]: { running: false, errorCode, errorMessage } }))
    }
  }

  const setAsDefaultModel = async (modelId: string) => {
    if (!modelId.trim() || isFixed) return
    let targetProvId = selectedId
    if (isCreating || dirty) {
      const saved = await persistCurrentGateway()
      if (!saved) return
      targetProvId = saved.id
    }
    setBusy(true)
    try {
      const res = await agent3.selectDefaultProvider(targetProvId, modelId.trim())
      setProviders((list) =>
        list.map((p) => (p.id === res.provider.id ? res.provider : { ...p, active: false })),
      )
      void loadStoreProviders()
      setStatus(t('settings.provider.defaultSet', { model: modelId.trim() }))
    } catch (err) {
      setStatus(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const applyModelToThread = async (modelId: string) => {
    if (!modelId.trim() || !activeThreadId || runActive) return
    let targetProvId = selectedId
    if (!isFixed && (isCreating || dirty)) {
      const saved = await persistCurrentGateway()
      if (!saved) return
      targetProvId = saved.id
    }
    setBusy(true)
    try {
      const ok = await updateThreadModel(targetProvId, modelId.trim())
      if (ok) {
        setStatus(t('settings.provider.threadSet', { model: modelId.trim() }))
      }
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

  const filterNeedle = modelFilter.trim().toLowerCase()
  const visibleRows = models
    .map((model, idx) => ({ model, idx }))
    .filter(
      ({ model }) =>
        !filterNeedle ||
        model.id.toLowerCase().includes(filterNeedle) ||
        (model.label || '').toLowerCase().includes(filterNeedle),
    )

  const renderProbeCell = (model: DraftModelRow) => {
    const mid = model.id.trim()
    const rowKey = model._rowKey
    const probe = probes[rowKey]
    if (probe?.running) {
      return <span className="prov-probe-badge is-running">{t('settings.provider.testingShort')}</span>
    }
    if (probe?.result) {
      const r = probe.result
      let label = `✓ ${r.latency_ms} ms`
      let cls = 'is-ok'
      if (r.status === 'tools_unverified') {
        label = t('settings.provider.probeUnverified')
        cls = 'is-warn'
      } else if (r.status === 'stream_error') {
        label = t('settings.provider.probeStreamError')
        cls = 'is-err'
      } else if (r.status === 'tool_call_error') {
        label = t('settings.provider.probeToolError')
        cls = 'is-err'
      }
      return (
        <span className="prov-probe-wrap">
          <button
            type="button"
            className={`prov-probe-badge ${cls}`}
            data-testid={`settings-model-probe-badge-${mid}`}
            onClick={() => setExpandedDiagKey((cur) => (cur === rowKey ? null : rowKey))}
          >
            {label}
          </button>
          <button
            type="button"
            className="prov-retest-btn"
            aria-label={t('settings.provider.testShort')}
            title={t('settings.provider.testShort')}
            disabled={busy || !baseUrl.trim()}
            onClick={() => void testModel(model)}
          >
            ↻
          </button>
        </span>
      )
    }
    if (probe?.errorMessage) {
      const isAuth =
        probe.errorCode === 'PROVIDER_AUTH_FAILED'
        || probe.errorCode === 'AUTH_FAILED'
        || probe.errorCode === 'HTTP_401'
      const label = isAuth ? t('settings.provider.probeAuthError') : t('settings.provider.probeConnError')
      return (
        <span className="prov-probe-wrap">
          <button
            type="button"
            className="prov-probe-badge is-err"
            data-testid={`settings-model-probe-badge-${mid}`}
            onClick={() => setExpandedDiagKey((cur) => (cur === rowKey ? null : rowKey))}
          >
            {label}
          </button>
          <button
            type="button"
            className="prov-retest-btn"
            aria-label={t('settings.provider.testShort')}
            title={t('settings.provider.testShort')}
            disabled={busy || !baseUrl.trim()}
            onClick={() => void testModel(model)}
          >
            ↻
          </button>
        </span>
      )
    }
    return (
      <Button
        variant="ghost"
        size="xs"
        disabled={busy || !mid || !baseUrl.trim()}
        data-testid={`settings-model-test-${mid || 'new'}`}
        onClick={() => void testModel(model)}
      >
        {t('settings.provider.testShort')}
      </Button>
    )
  }

  return (
    <div className="prov-layout" data-testid="settings-provider-pane">
      <div className="prov-split">
        <aside className="prov-rail" aria-label={t('settings.provider.gatewaysTitle')}>
          <div className="prov-rail-head">
            <span className="prov-rail-title">{t('settings.provider.gatewaysTitle')}</span>
            <Button
              variant="ghost"
              size="xs"
              disabled={busy || isFixed}
              data-testid="settings-provider-add"
              onClick={startNewGateway}
            >
              {t('settings.provider.add')}
            </Button>
          </div>
          <div className="prov-rail-list">
            {providers.map((item) => {
              const enabledCount = (item.models ?? []).filter((m) => m.enabled !== false).length
              const selected = !isCreating && item.id === selectedId
              return (
                <button
                  key={item.id}
                  type="button"
                  data-testid={`settings-gateway-item-${item.id}`}
                  className={`prov-rail-item${selected ? ' is-selected' : ''}`}
                  onClick={() => selectGateway(item)}
                >
                  <span className="prov-rail-item-name">
                    {item.active && <span className="prov-default-dot" aria-hidden="true" />}
                    <span>{item.name}</span>
                  </span>
                  <span className="prov-rail-item-meta">{enabledCount}</span>
                </button>
              )
            })}
            {isCreating && (
              <div className="prov-rail-item is-selected">
                <span className="prov-rail-item-name">{name.trim() || t('settings.provider.newGatewayLabel')}</span>
              </div>
            )}
          </div>
        </aside>

        <section className="prov-detail" data-testid="settings-provider-card">
          <div className="prov-detail-head">
            <span className="settings-row-title">
              {isCreating ? t('settings.provider.newGatewayLabel') : name || selectedId}
              {dirty ? ' *' : ''}
            </span>
            <div className="settings-inline">
              {activeProvider && !isCreating && !isFixed && (
                <Button
                  variant="ghost"
                  size="xs"
                  disabled={busy || (activeProvider.active && providers.length > 1)}
                  data-testid="settings-provider-delete"
                  onClick={() => void deleteCurrentGateway()}
                >
                  {t('settings.provider.delete')}
                </Button>
              )}
              {!isFixed && (
                <Button
                  variant="primary"
                  size="xs"
                  disabled={busy || !baseUrl.trim()}
                  data-testid="settings-provider-save"
                  onClick={() => void persistCurrentGateway()}
                >
                  {t('settings.provider.saveGateway')}
                </Button>
              )}
            </div>
          </div>

          <div className="settings-grid">
            <label className="settings-field">
              <span>{t('settings.provider.name')}</span>
              <input
                className="settings-input"
                data-testid="settings-provider-name"
                disabled={isFixed}
                value={name}
                placeholder={t('settings.provider.namePlaceholder')}
                onChange={(e) => {
                  setName(e.target.value)
                  setDirty(true)
                }}
              />
            </label>
            <label className="settings-field">
              <span>{t('settings.provider.baseUrl')}</span>
              <input
                className="settings-input"
                data-testid="settings-provider-url"
                disabled={isFixed}
                value={baseUrl}
                placeholder={t('settings.provider.baseUrlPlaceholder')}
                onChange={(e) => {
                  setBaseUrl(e.target.value)
                  setDirty(true)
                  invalidateAllProbes()
                }}
              />
            </label>
          </div>

          <div className="prov-key-row">
            <label className="settings-field" style={{ flex: 1 }}>
              <span>{t('settings.provider.apiKey')}</span>
              <input
                className="settings-input"
                type="password"
                data-testid="settings-provider-apikey"
                disabled={isFixed}
                value={apiKey}
                placeholder={
                  activeProvider?.key_present && !clearKey
                    ? activeProvider.key_hint
                      ? `${t('settings.provider.configured')} (${activeProvider.key_hint})`
                      : t('settings.provider.configured')
                    : t('settings.provider.optional')
                }
                onChange={(e) => {
                  setApiKey(e.target.value)
                  if (e.target.value) setClearKey(false)
                  setDirty(true)
                  invalidateAllProbes()
                }}
              />
            </label>
            {activeProvider?.key_present && !isFixed && (
              <label className="settings-checkbox prov-clear-key">
                <input
                  type="checkbox"
                  data-testid="settings-provider-clear-key"
                  checked={clearKey}
                  onChange={(e) => {
                    setClearKey(e.target.checked)
                    if (e.target.checked) setApiKey('')
                    setDirty(true)
                    invalidateAllProbes()
                  }}
                />
                <span>{t('settings.provider.clearKey')}</span>
              </label>
            )}
          </div>

          <details className="settings-details">
            <summary>{t('settings.provider.advanced')}</summary>
            <div className="settings-details-body">
              <div className="settings-grid">
                <label className="settings-field">
                  <span>{t('settings.provider.protocol')}</span>
                  <select
                    className="settings-select"
                    data-testid="settings-provider-protocol"
                    disabled={isFixed}
                    value={protocol}
                    onChange={(e) => {
                      setProtocol(e.target.value as ProviderThinkingProtocol)
                      setDirty(true)
                      invalidateAllProbes()
                    }}
                  >
                    <option value="auto">{t('settings.provider.protocolAuto')}</option>
                    <option value="openai">{t('settings.provider.protocolOpenai')}</option>
                    <option value="deepseek">DeepSeek</option>
                    <option value="qwen">Qwen</option>
                  </select>
                </label>
                <label className="settings-field">
                  <span>{t('settings.provider.timeoutSeconds')}</span>
                  <input
                    className="settings-input"
                    type="number"
                    min="5"
                    max="600"
                    step="5"
                    data-testid="settings-provider-timeout"
                    disabled={isFixed}
                    value={timeoutS}
                    placeholder="180"
                    onChange={(e) => {
                      setTimeoutS(e.target.value)
                      setDirty(true)
                    }}
                  />
                </label>
              </div>
              <label className="settings-checkbox">
                <input
                  type="checkbox"
                  data-testid="settings-provider-skip-tls"
                  disabled={isFixed}
                  checked={skipTls}
                  onChange={(e) => {
                    setSkipTls(e.target.checked)
                    setDirty(true)
                    invalidateAllProbes()
                  }}
                />
                <span>{t('settings.provider.skipTlsVerify')}</span>
              </label>
              <label className="settings-field">
                <span>{t('settings.provider.extraHeaders')}</span>
                <textarea
                  className="settings-textarea"
                  data-testid="settings-provider-headers"
                  disabled={isFixed}
                  value={headersText}
                  placeholder={t('settings.provider.extraHeadersPlaceholder')}
                  onChange={(e) => {
                    setHeadersText(e.target.value)
                    setDirty(true)
                    invalidateAllProbes()
                  }}
                />
              </label>
            </div>
          </details>

          <div className="prov-models-bar">
            <span className="settings-row-title">{t('settings.provider.modelsTitle', { count: models.length })}</span>
            <div className="settings-inline">
              {models.length > 5 && (
                <input
                  className="settings-input prov-filter-input"
                  value={modelFilter}
                  placeholder={t('settings.provider.filterModels')}
                  onChange={(e) => setModelFilter(e.target.value)}
                />
              )}
              <Button
                variant="subtle"
                size="xs"
                disabled={busy || !baseUrl.trim()}
                data-testid="settings-provider-fetch"
                onClick={() => void fetchGatewayModels()}
              >
                {t('settings.provider.fetchModels')}
              </Button>
              {!isFixed && (
                <Button
                  variant="ghost"
                  size="xs"
                  disabled={busy}
                  data-testid="settings-provider-add-model"
                  onClick={addManualModel}
                >
                  {t('settings.provider.addModel')}
                </Button>
              )}
            </div>
          </div>

          {visibleRows.length > 0 && (
            <div className="prov-table-wrap">
              <div className="prov-table-head">
                <span>{t('settings.provider.colEnabled')}</span>
                <span>{t('settings.provider.colModel')}</span>
                <span>{t('settings.provider.colContext')}</span>
                <span>{t('settings.provider.colTest')}</span>
                <span>{t('settings.provider.colActions')}</span>
              </div>
              {visibleRows.map(({ model, idx }) => {
                const isDefault = Boolean(activeProvider?.active && activeProvider.default_model === model.id && model.id)
                const rowKey = model._rowKey
                const isExpanded = expandedModelKey === rowKey
                const mid = model.id.trim()
                const probe = probes[rowKey]
                const showDiag = Boolean(expandedDiagKey === rowKey && (probe?.result || probe?.errorMessage))
                const presetMatch = CONTEXT_WINDOW_PRESETS.includes(
                  (model.context_window ?? 131_072) as (typeof CONTEXT_WINDOW_PRESETS)[number],
                )
                  ? String(model.context_window)
                  : 'custom'

                return (
                  <div key={rowKey} className="prov-model-group">
                    <div className="prov-table-row" data-testid={`settings-model-row-${mid || idx}`}>
                      <input
                        type="checkbox"
                        aria-label={t('settings.provider.colEnabled')}
                        disabled={isFixed}
                        checked={model.enabled !== false}
                        onChange={(e) => updateModelAt(idx, { enabled: e.target.checked })}
                      />
                      <button
                        type="button"
                        className="prov-model-name-btn"
                        onClick={() => setExpandedModelKey(isExpanded ? null : rowKey)}
                      >
                        <span className="prov-model-name-text">{model.label || model.id || t('settings.provider.unnamedModel')}</span>
                        {isDefault && <span className="prov-default-badge">{t('settings.provider.defaultBadge')}</span>}
                      </button>
                      <span className="prov-ctx-badge">{formatContextWindow(model.context_window)}</span>
                      <div className="prov-test-cell">{renderProbeCell(model)}</div>
                      <div className="prov-actions-cell">
                        <button
                          type="button"
                          className="prov-icon-btn"
                          aria-label={t('settings.provider.editModel')}
                          onClick={() => setExpandedModelKey(isExpanded ? null : rowKey)}
                        >
                          {isExpanded ? '▴' : '⋯'}
                        </button>
                        {!isFixed && (
                          <button
                            type="button"
                            className="prov-icon-btn"
                            aria-label={t('settings.provider.removeModel')}
                            onClick={() => removeModelAt(idx)}
                          >
                            ×
                          </button>
                        )}
                      </div>
                    </div>

                    {showDiag && (
                      <div className="prov-diag-row" data-testid={`settings-model-diag-${mid}`}>
                        {probe?.result?.detail || probe?.errorMessage}
                        {probe?.result?.error_code || probe?.errorCode ? (
                          <span className="prov-diag-code"> [{probe?.result?.error_code || probe?.errorCode}]</span>
                        ) : null}
                      </div>
                    )}

                    {isExpanded && (
                      <div className="prov-model-editor" data-testid={`settings-model-editor-${mid || idx}`}>
                        <div className="settings-grid">
                          <label className="settings-field">
                            <span>{t('settings.provider.modelId')}</span>
                            <input
                              className="settings-input"
                              disabled={isFixed}
                              value={model.id}
                              placeholder="deepseek-v4"
                              onChange={(e) => updateModelAt(idx, { id: e.target.value, label: model.label === model.id ? e.target.value : model.label }, true)}
                            />
                          </label>
                          <label className="settings-field">
                            <span>{t('settings.provider.modelLabel')}</span>
                            <input
                              className="settings-input"
                              disabled={isFixed}
                              value={model.label}
                              placeholder={model.id}
                              onChange={(e) => updateModelAt(idx, { label: e.target.value })}
                            />
                          </label>
                        </div>

                        <div className="prov-editor-row-3">
                          <label className="settings-field">
                            <span>{t('settings.provider.contextWindow')}</span>
                            <div className="settings-inline">
                              <select
                                className="settings-select"
                                disabled={isFixed}
                                value={presetMatch}
                                onChange={(e) => {
                                  if (e.target.value !== 'custom') {
                                    updateModelAt(idx, {
                                      context_window: Number(e.target.value),
                                      context_window_manual: true,
                                    })
                                  }
                                }}
                              >
                                {CONTEXT_WINDOW_PRESETS.map((preset) => (
                                  <option key={preset} value={String(preset)}>
                                    {formatContextWindow(preset)}
                                  </option>
                                ))}
                                <option value="custom">{t('settings.provider.customCtx')}</option>
                              </select>
                              <input
                                className="settings-input"
                                type="number"
                                min="8192"
                                max="2097152"
                                step="1024"
                                style={{ width: 92 }}
                                disabled={isFixed}
                                value={model.context_window ?? 131_072}
                                onChange={(e) => {
                                  const num = Number(e.target.value)
                                  if (Number.isFinite(num)) {
                                    updateModelAt(idx, {
                                      context_window: num,
                                      context_window_manual: true,
                                    })
                                  }
                                }}
                              />
                            </div>
                          </label>

                          <label className="settings-field">
                            <span>{t('settings.provider.maxOutput')}</span>
                            <input
                              className="settings-input"
                              type="number"
                              min="64"
                              max="524288"
                              disabled={isFixed}
                              value={model.max_output_tokens ?? ''}
                              placeholder={t('settings.provider.defaultPlaceholder')}
                              onChange={(e) => {
                                const trimmed = e.target.value.trim()
                                updateModelAt(idx, {
                                  max_output_tokens: trimmed ? Number(trimmed) || null : null,
                                })
                              }}
                            />
                          </label>

                          <label className="settings-field">
                            <span>{t('settings.provider.visionInput')}</span>
                            <select
                              className="settings-select"
                              disabled={isFixed}
                              value={model.vision ?? 'auto'}
                              onChange={(e) => updateModelAt(idx, { vision: e.target.value as ProviderVisionMode })}
                            >
                              <option value="auto">{t('settings.provider.visionAuto')}</option>
                              <option value="on">{t('settings.provider.visionOn')}</option>
                              <option value="off">{t('settings.provider.visionOff')}</option>
                            </select>
                          </label>
                        </div>

                        {model.id.trim() && (
                          <div className="settings-inline" style={{ justifyContent: 'flex-end' }}>
                            {activeThreadId && (
                              <Button
                                variant="ghost"
                                size="xs"
                                disabled={
                                  busy
                                  || runActive
                                  || model.enabled === false
                                  || (activeThread?.provider_id === selectedId && activeThread?.model_id === model.id.trim())
                                }
                                data-testid={`settings-model-use-thread-${model.id.trim()}`}
                                onClick={() => void applyModelToThread(model.id)}
                              >
                                {activeThread?.provider_id === selectedId && activeThread?.model_id === model.id.trim()
                                  ? t('settings.provider.inCurrentThread')
                                  : t('settings.provider.useInThread')}
                              </Button>
                            )}
                            {!isFixed && (
                              <Button
                                variant={isDefault ? 'ghost' : 'subtle'}
                                size="xs"
                                disabled={busy || isDefault || model.enabled === false}
                                data-testid={`settings-model-default-${model.id.trim()}`}
                                onClick={() => void setAsDefaultModel(model.id)}
                              >
                                {isDefault ? t('settings.provider.isDefault') : t('settings.provider.setDefault')}
                              </Button>
                            )}
                          </div>
                        )}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          )}
        </section>
      </div>

      {embedder && (
        <details className="settings-details">
          <summary>{t('settings.embedder.title')}</summary>
          <div className="settings-details-body">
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
        </details>
      )}
    </div>
  )
}
