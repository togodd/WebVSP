/**
 * Compact per-thread Model & Reasoning selector mounted inside the Copilot Composer bottom bar.
 * - Grouped searchable popover by intranet gateway; displays context window per model.
 * - Reasoning dropdown renders ONLY when the bound model supports explicit reasoning options.
 * - Locks during active runs and while PATCH is in flight; narrow-sidebar & Chrome 109 safe.
 */
import { useMemo, useState } from 'react'
import { useAgent } from '../../agent/store'
import {
  formatContextWindow,
  parseThreadReasoningEffort,
  type ThreadReasoningEffort,
} from '../../agent/workbench/reasoning'
import { Popover } from '../../design-system/primitives'
import { useAgentStore } from '../../domain/agent/agentStore'
import { useT, type I18nKey } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'

const EFFORT_KEYS: Record<ThreadReasoningEffort, I18nKey> = {
  default: 'copilot.model.effortDefault',
  off: 'copilot.model.effortOff',
  low: 'copilot.model.effortLow',
  medium: 'copilot.model.effortMedium',
}

export function ComposerModelBar() {
  const t = useT()
  const connected = useAgent((s) => s.connected)
  const providers = useAgentStore((s) => s.providers)
  const threads = useAgentStore((s) => s.threads)
  const activeThreadId = useAgentStore((s) => s.activeThreadId)
  const runActive = useAgentStore((s) => s.runActive)
  const stopping = useAgentStore((s) => s.stopping)
  const modelSwitching = useAgentStore((s) => s.modelSwitching)
  const updateThreadModel = useAgentStore((s) => s.updateThreadModel)
  const updateThreadReasoning = useAgentStore((s) => s.updateThreadReasoning)
  const loadProviders = useAgentStore((s) => s.loadProviders)
  const setSettingsOpen = useLayoutStore((s) => s.setSettingsOpen)

  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')

  const activeThread = useMemo(
    () => threads.find((item) => item.id === activeThreadId) ?? null,
    [threads, activeThreadId],
  )

  const enabledGroups = useMemo(() => {
    const needle = query.trim().toLowerCase()
    return providers
      .filter((p) => p.enabled)
      .map((p) => {
        const enabledModels = (p.models ?? []).filter((m) => m.enabled !== false)
        const list =
          enabledModels.length > 0
            ? enabledModels
            : p.default_model
              ? [{ id: p.default_model, label: p.default_model, context_window: 131_072, capabilities: [] as never[] }]
              : []
        const filtered = needle
          ? list.filter(
              (m) =>
                m.id.toLowerCase().includes(needle) ||
                (m.label || '').toLowerCase().includes(needle) ||
                p.name.toLowerCase().includes(needle),
            )
          : list
        return { provider: p, models: filtered }
      })
      .filter((g) => g.models.length > 0)
  }, [providers, query])

  const totalModelCount = useMemo(
    () =>
      providers.reduce(
        (sum, p) => sum + (p.enabled ? (p.models ?? []).filter((m) => m.enabled !== false).length : 0),
        0,
      ),
    [providers],
  )

  if (!connected) return null

  const locked = runActive || stopping || modelSwitching || !activeThreadId
  const bindingInvalid = Boolean(activeThread?.binding_invalid)
  const boundProvId = activeThread?.resolved_provider_id ?? activeThread?.provider_id ?? null
  const boundModelId = activeThread?.resolved_model_id ?? activeThread?.model_id ?? null
  const isFixed = providers.some((p) => p.fixed)

  // Find display label and context window from provider catalog when available.
  const boundProvider = boundProvId ? providers.find((p) => p.id === boundProvId) : undefined
  const boundModelMeta = boundModelId
    ? boundProvider?.models?.find((m) => m.id === boundModelId)
    : undefined
  const displayModel = bindingInvalid
    ? t('copilot.model.reselect')
    : boundModelMeta?.label || boundModelId || t('copilot.model.configure')
  const displayCtx =
    !bindingInvalid && boundModelId
      ? formatContextWindow(activeThread?.context_budget ?? boundModelMeta?.context_window)
      : ''

  const supportedEfforts = bindingInvalid ? [] : (activeThread?.supported_reasoning_efforts ?? [])
  const currentEffort = parseThreadReasoningEffort(activeThread?.reasoning_effort)
  const effectiveEffort: ThreadReasoningEffort = supportedEfforts.includes(currentEffort)
    ? currentEffort
    : (supportedEfforts[0] ?? 'default')

  const handleOpenChange = (next: boolean) => {
    setOpen(next)
    if (next) {
      setQuery('')
      void loadProviders()
    }
  }

  return (
    <div className="composer-model-controls">
      <Popover
        open={open}
        onOpenChange={handleOpenChange}
        align="left"
        trigger={
          <button
            type="button"
            className={`composer-model-pill${bindingInvalid || !boundModelId ? ' is-warn' : ''}`}
            disabled={locked || (isFixed && !bindingInvalid)}
            data-testid="composer-model-trigger"
            title={
              bindingInvalid
                ? activeThread?.binding_error || t('copilot.model.reselect')
                : boundModelId
                  ? `${boundProvider?.name ? `${boundProvider.name} · ` : ''}${boundModelId}${displayCtx ? ` · ${displayCtx}` : ''}`
                  : t('copilot.model.configure')
            }
          >
            <span className="composer-model-name">{displayModel}</span>
            {displayCtx && <span className="composer-model-ctx">{displayCtx}</span>}
            {(!isFixed || bindingInvalid) && <span className="composer-pill-caret" aria-hidden="true">▾</span>}
          </button>
        }
      >
        <div className="composer-model-pop" data-testid="composer-model-popover">
          {totalModelCount > 5 && (
            <input
              className="composer-model-search"
              value={query}
              placeholder={t('copilot.model.searchPlaceholder')}
              onChange={(e) => setQuery(e.target.value)}
            />
          )}
          <div className="composer-model-list">
            {enabledGroups.length === 0 ? (
              <div className="composer-model-empty">{t('copilot.model.empty')}</div>
            ) : (
              enabledGroups.map(({ provider, models }) => (
                <div key={provider.id} className="composer-model-group">
                  <div className="composer-model-group-title">{provider.name}</div>
                  {models.map((m) => {
                    const selected = !bindingInvalid && boundProvId === provider.id && boundModelId === m.id
                    const explicitlyBound =
                      !bindingInvalid && activeThread?.provider_id === provider.id && activeThread?.model_id === m.id
                    return (
                      <button
                        key={`${provider.id}:${m.id}`}
                        type="button"
                        className={`composer-model-opt${selected ? ' is-selected' : ''}`}
                        data-testid={`composer-model-opt-${provider.id}-${m.id}`}
                        onClick={() => {
                          setOpen(false)
                          if (!explicitlyBound) void updateThreadModel(provider.id, m.id)
                        }}
                      >
                        <span className="composer-model-opt-label">
                          <span className="composer-model-opt-check" aria-hidden="true">
                            {selected ? '✓' : ''}
                          </span>
                          <span className="composer-model-opt-text">{m.label || m.id}</span>
                        </span>
                        <span className="composer-model-opt-ctx">{formatContextWindow(m.context_window)}</span>
                      </button>
                    )
                  })}
                </div>
              ))
            )}
          </div>
          <div className="composer-model-foot">
            <button
              type="button"
              className="composer-model-settings-btn"
              data-testid="composer-open-model-settings"
              onClick={() => {
                setOpen(false)
                setSettingsOpen(true, 'provider')
              }}
            >
              {t('copilot.model.openSettings')}
            </button>
          </div>
        </div>
      </Popover>

      {supportedEfforts.length > 0 && (
        <select
          className="composer-effort-select"
          aria-label={t('copilot.model.effortAria')}
          data-testid="composer-reasoning-select"
          disabled={locked}
          value={effectiveEffort}
          onChange={(e) => void updateThreadReasoning(e.target.value as ThreadReasoningEffort)}
        >
          {supportedEfforts.map((effort) => (
            <option key={effort} value={effort}>
              {t('copilot.model.effortPrefix', { level: t(EFFORT_KEYS[effort]) })}
            </option>
          ))}
        </select>
      )}
    </div>
  )
}
