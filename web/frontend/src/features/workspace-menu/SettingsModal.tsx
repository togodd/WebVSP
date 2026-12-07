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
import { useLocale, useT } from '../../i18n'
import { useLayoutStore, type KeymapScheme, type ViewportBg } from '../../shell/layoutStore'
import './menu.css'

type SettingsTab = 'local' | 'provider' | 'permissions' | 'knowledge' | 'skills_memory'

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
  const zh = locale === 'zh'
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

  useEffect(() => {
    if (!open || !connected) return
    let active = true
    setStatus('')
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
      setStatus(zh ? `已保存并启用模型服务：${updated.name} (${updated.default_model})` : `Saved & activated: ${updated.name}`)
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
      setStatus(zh ? `已拉取 ${res.models.length} 个可用模型` : `Fetched ${res.models.length} models`)
    } catch (err) {
      setStatus(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const testActiveProvider = async () => {
    setBusy(true)
    setStatus(zh ? '正在测试模型连通性…' : 'Testing provider connection…')
    try {
      const res = await agent3.testProvider({
        provider_id: selectedProvId || undefined,
        base_url: provBaseUrl.trim() || undefined,
        model: provModel.trim() || undefined,
        api_key: provApiKey.trim() || undefined,
        reasoning_effort: reasoningEffort,
      })
      setStatus(
        zh
          ? `连接正常：${res.model} · 延迟 ${res.latency_ms} ms`
          : `Connected: ${res.model} · ${res.latency_ms} ms`,
      )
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
      setStatus(zh ? `向量检索配置已保存 (${saved.mode})` : `Embedder saved (${saved.mode})`)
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
      setStatus(zh ? '权限策略已更新' : 'Permission policy saved')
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
      setStatus(zh ? `找到 ${res.results.length} 条相关片段` : `Found ${res.results.length} matches`)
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
                  <span className="settings-row-title">{zh ? '界面语言' : 'Interface Language'}</span>
                  <span className="settings-row-sub">{zh ? '切换中英文工作台与原生菜单标签' : 'Switch Studio & native mirror UI language'}</span>
                </div>
                <select
                  className="settings-select"
                  data-testid="settings-locale-select"
                  value={locale}
                  onChange={(e) => setLocale(e.target.value as 'zh' | 'en')}
                >
                  <option value="zh">简体中文</option>
                  <option value="en">English</option>
                </select>
              </div>

              <div className="settings-row">
                <div className="settings-row-info">
                  <span className="settings-row-title">{zh ? '工程显示单位制' : 'Display Unit System'}</span>
                  <span className="settings-row-sub">{zh ? '底层账本恒为 SI 存储，切换即同步转换全部工程图表' : 'Canonical SI persisted; converts charts & tables immediately'}</span>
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
                  <span className="settings-row-sub">{zh ? '默认 Studio CAD 保留 OpenVSP 原生 R/X 快捷键' : 'Default Studio CAD preserves native OpenVSP R/X bindings'}</span>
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
                  <span className="settings-row-title">{zh ? '3D 视口背景' : '3D Viewport Backdrop'}</span>
                  <span className="settings-row-sub">{zh ? '评审截图推荐浅色白纸画布' : 'Paper backdrop is ideal for design review captures'}</span>
                </div>
                <select
                  className="settings-select"
                  data-testid="settings-backdrop-select"
                  value={viewportBg}
                  onChange={(e) => setViewportBg(e.target.value as ViewportBg)}
                >
                  <option value="dark">{zh ? '深空暗房 (Dark)' : 'Darkroom'}</option>
                  <option value="studio">{zh ? '中灰影棚 (Studio)' : 'Studio Gray'}</option>
                  <option value="paper">{zh ? '浅色白纸 (Paper)' : 'Paper Light'}</option>
                </select>
              </div>

              <div className="settings-card">
                <span className="settings-row-title">{zh ? 'AI Token 估算单价（可选，本地保存）' : 'AI Token Pricing Estimate (Optional, Local Only)'}</span>
                <span className="settings-row-sub">
                  {zh ? '设为 0 则隐藏估算费用；仅用于右侧面板实时显示估算 USD 费用' : 'Set to 0 to hide cost estimate; used for live USD display in Copilot'}
                </span>
                <div className="settings-grid">
                  <label className="settings-field">
                    <span>{zh ? '输入单价 (USD / 1M tokens)' : 'Input (USD / 1M tokens)'}</span>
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
                    <span>{zh ? '输出单价 (USD / 1M tokens)' : 'Output (USD / 1M tokens)'}</span>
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
                  <span className="settings-row-title">{zh ? '重置面板布局' : 'Reset Workspace Layout'}</span>
                  <span className="settings-row-sub">{zh ? '恢复左右侧栏宽度、底栏高度与默认停靠状态' : 'Restore default panel widths, deck height, and dock state'}</span>
                </div>
                <Button variant="ghost" size="xs" data-testid="settings-reset-layout" onClick={resetLayout}>
                  {zh ? '重置布局' : 'Reset Layout'}
                </Button>
              </div>
            </div>
          ) : !connected ? (
            <div className="settings-status" data-testid="settings-backend-offline">
              <div style={{ marginBottom: 8 }}>
                {zh
                  ? '当前运行于纯前端 CAD 模式（未连接 AI 后端）。本地偏好标签页仍可完整使用；启动后端后可配置模型、权限、知识库与 Skills。'
                  : 'Running in standalone CAD mode (Agent backend offline). Local Preferences remain available; reconnect to configure Models, Permissions, Knowledge, and Skills.'}
              </div>
              <Button variant="subtle" size="xs" onClick={() => void connectAgent()}>
                {t('studio.reconnect')}
              </Button>
            </div>
          ) : tab === 'provider' ? (
            <>
              <div className="settings-row">
                <div className="settings-row-info">
                  <span className="settings-row-title">{zh ? '推理深度' : 'Reasoning Effort'}</span>
                  <span className="settings-row-sub">
                    {zh ? '控制气动权衡与复杂建模推理预算' : 'Reasoning budget for aerodynamic trade studies'}
                  </span>
                </div>
                <select
                  className="settings-select"
                  value={reasoningEffort}
                  onChange={(e) => setReasoningEffort(e.target.value as ReasoningEffort)}
                >
                  {REASONING_EFFORTS.map((e) => (
                    <option key={e} value={e}>
                      {zh
                        ? ({
                            none: '关闭',
                            minimal: '极简',
                            low: '低',
                            medium: '中',
                            high: '高',
                            xhigh: '极高',
                          }[e] ?? e)
                        : ({
                            none: 'Off',
                            minimal: 'Minimal',
                            low: 'Low',
                            medium: 'Medium',
                            high: 'High',
                            xhigh: 'Max',
                          }[e] ?? e)}
                    </option>
                  ))}
                </select>
              </div>

              {providers.length > 0 && (
                <div className="settings-card">
                  <div className="settings-inline" style={{ justifyContent: 'space-between' }}>
                    <span className="settings-row-title">{zh ? '模型服务商切换与配置' : 'Provider Configuration'}</span>
                    <select
                      className="settings-select"
                      value={selectedProvId}
                      onChange={(e) => syncProviderDraft(providers.find((p) => p.id === e.target.value))}
                    >
                      {providers.map((p) => (
                        <option key={p.id} value={p.id}>
                          {p.name}{p.active ? (zh ? ' (当前)' : ' (Active)') : ''}
                        </option>
                      ))}
                    </select>
                  </div>

                  <div className="settings-grid">
                    <label className="settings-field">
                      <span>{zh ? '接口地址 (Base URL)' : 'Base URL'}</span>
                      <input className="settings-input" value={provBaseUrl} onChange={(e) => setProvBaseUrl(e.target.value)} />
                    </label>
                    <label className="settings-field">
                      <span>{zh ? '默认模型' : 'Default Model'}</span>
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
                      {zh ? '访问密钥 (API Key)' : 'API Key'}{' '}
                      {activeProv?.key_present ? `(${activeProv.key_hint || (zh ? '已配置' : 'Configured')})` : ''}
                    </span>
                    <input
                      className="settings-input"
                      type="password"
                      value={provApiKey}
                      onChange={(e) => setProvApiKey(e.target.value)}
                      placeholder={zh ? '留空保持已有密钥不变' : 'Leave blank to keep stored key'}
                    />
                  </label>

                  <div className="settings-inline" style={{ justifyContent: 'flex-end' }}>
                    <Button variant="ghost" size="xs" disabled={busy} onClick={() => void fetchProviderModels()}>
                      {zh ? '拉取模型列表' : 'Fetch Models'}
                    </Button>
                    <Button variant="subtle" size="xs" disabled={busy} onClick={() => void testActiveProvider()}>
                      {zh ? '测试连接' : 'Test'}
                    </Button>
                    <Button variant="primary" size="xs" disabled={busy} onClick={() => void saveAndActivateProvider()}>
                      {zh ? '保存并启用' : 'Save & Activate'}
                    </Button>
                  </div>
                </div>
              )}

              {embedder && (
                <div className="settings-card">
                  <span className="settings-row-title">{zh ? '知识库向量嵌入 (Embedder)' : 'Knowledge Embedder'}</span>
                  <div className="settings-grid">
                    <label className="settings-field">
                      <span>{zh ? '模式' : 'Mode'}</span>
                      <select className="settings-select" value={embMode} onChange={(e) => setEmbMode(e.target.value as EmbedderMode)}>
                        <option value="lexical">{zh ? '词法检索 (内置)' : 'Lexical (Built-in)'}</option>
                        <option value="openai_compat">{zh ? 'OpenAI 兼容向量接口' : 'OpenAI-Compatible'}</option>
                        <option value="ollama">{zh ? 'Ollama 本地向量' : 'Ollama Local'}</option>
                      </select>
                    </label>
                    <label className="settings-field">
                      <span>{zh ? '嵌入模型' : 'Model'}</span>
                      <input className="settings-input" value={embModel} onChange={(e) => setEmbModel(e.target.value)} />
                    </label>
                  </div>
                  {embMode !== 'lexical' && (
                    <label className="settings-field">
                      <span>{zh ? '接口地址 (Base URL)' : 'Base URL'}</span>
                      <input className="settings-input" value={embBaseUrl} onChange={(e) => setEmbBaseUrl(e.target.value)} />
                    </label>
                  )}
                  <div className="settings-inline" style={{ justifyContent: 'flex-end' }}>
                    <Button variant="subtle" size="xs" disabled={busy} onClick={() => void saveEmbedder()}>
                      {zh ? '保存嵌入配置' : 'Save Embedder'}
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
                        {zh ? policy.domains[domain]?.zh ?? domain : policy.domains[domain]?.en ?? domain}
                      </span>
                      <span className="settings-row-sub">
                        {(zh ? policy.domains[domain]?.capabilities?.zh : policy.domains[domain]?.capabilities?.en)?.join(' · ') ?? ''}
                      </span>
                    </div>
                    <select
                      className="settings-select"
                      disabled={busy}
                      value={policy[domain]}
                      onChange={(e) => void updatePolicy(domain, e.target.value as PolicyChoice)}
                    >
                      <option value="allow">{zh ? '自动允许' : 'Allow'}</option>
                      <option value="ask">{zh ? '执行前审批' : 'Ask'}</option>
                      {domain !== 'isolated_modeling' && <option value="deny">{zh ? '禁止' : 'Deny'}</option>}
                    </select>
                  </div>
                ))
              ) : (
                <div className="settings-status">{zh ? '正在读取权限策略…' : 'Loading permissions…'}</div>
              )}

              {grants.length > 0 && (
                <div className="settings-card">
                  <span className="settings-row-title">{zh ? `已授予免审批白名单 (${grants.length})` : `Active Grants (${grants.length})`}</span>
                  <div className="settings-list">
                    {grants.map((g) => (
                      <div key={g.id} className="settings-list-item">
                        <span>
                          {g.tool} ·{' '}
                          {zh
                            ? ({ once: '单次', thread: '当前会话', project: '整个项目' }[g.scope] ?? g.scope)
                            : ({ once: 'Once', thread: 'Thread', project: 'Project' }[g.scope] ?? g.scope)}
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
                          {zh ? '撤销' : 'Revoke'}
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
                  placeholder={zh ? '检索项目规范、气动手册或历史文档…' : 'Search knowledge sources…'}
                  onKeyDown={(e) => e.key === 'Enter' && void runKnowledgeSearch()}
                />
                <Button variant="subtle" size="xs" disabled={busy} onClick={() => void runKnowledgeSearch()}>
                  {zh ? '检索' : 'Search'}
                </Button>
                <Button variant="primary" size="xs" disabled={busy || !projectId} onClick={() => kbFileRef.current?.click()}>
                  {zh ? '上传文档' : 'Upload'}
                </Button>
                <Button
                  variant="ghost"
                  size="xs"
                  disabled={busy || !projectId}
                  onClick={() =>
                    projectId &&
                    void agent3.reindex(projectId).then((r) => setStatus(zh ? `重建索引完成：${r.chunks} 片段` : `Reindexed ${r.chunks} chunks`))
                  }
                >
                  {zh ? '重建索引' : 'Reindex'}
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
                          setStatus(zh ? `已上传并索引：${file.name}` : `Uploaded: ${file.name}`)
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
                <span className="settings-row-title">{zh ? `已索引文档 (${sources.length})` : `Sources (${sources.length})`}</span>
                <div className="settings-list">
                  {sources.length === 0 ? (
                    <span className="settings-row-sub">{zh ? '暂无知识库文档' : 'No knowledge sources'}</span>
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
                          {zh ? '移除' : 'Remove'}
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
                  <span className="settings-row-title">{zh ? `工程技能 (${skills.length})` : `Skills (${skills.length})`}</span>
                  <Button variant="subtle" size="xs" disabled={busy || !projectId} onClick={() => skillFileRef.current?.click()}>
                    {zh ? '上传技能' : 'Upload Skill'}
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
                            setStatus(zh ? `已安装技能：${file.name}` : `Installed skill: ${file.name}`)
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
                    <span className="settings-row-sub">{zh ? '暂无已加载技能' : 'No skills'}</span>
                  ) : (
                    skills.map((sk) => (
                      <div key={sk.id} className="settings-list-item">
                        <div className="settings-row-info">
                          <span>{sk.name} {sk.builtin ? (zh ? '(内置)' : '(Built-in)') : ''}</span>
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
                          {sk.enabled ? (zh ? '已启用' : 'Enabled') : zh ? '已停用' : 'Disabled'}
                        </Button>
                      </div>
                    ))
                  )}
                </div>
              </div>

              <div className="settings-card">
                <span className="settings-row-title">{zh ? `项目长期记忆 (${memories.length})` : `Project Memory (${memories.length})`}</span>
                <div className="settings-inline">
                  <input
                    className="settings-input"
                    style={{ flex: 1 }}
                    value={newMemText}
                    onChange={(e) => setNewMemText(e.target.value)}
                    placeholder={zh ? '记录一条工程偏好或约束事实…' : 'Add an engineering decision or preference…'}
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
                    {zh ? '添加' : 'Add'}
                  </Button>
                </div>
                <div className="settings-list">
                  {memories.length === 0 ? (
                    <span className="settings-row-sub">{zh ? '暂无记忆条目' : 'No project memories'}</span>
                  ) : (
                    memories.map((m) => (
                      <div key={m.id} className="settings-list-item">
                        <span>
                          [
                          {zh
                            ? ({ preference: '偏好', decision: '决策', assumption: '假设', fact: '事实' }[m.kind] ?? m.kind)
                            : ({ preference: 'Preference', decision: 'Decision', assumption: 'Assumption', fact: 'Fact' }[m.kind] ?? m.kind)}
                          ] {m.text}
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
                              {zh ? '批准' : 'Approve'}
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
                            {zh ? '遗忘' : 'Forget'}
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
