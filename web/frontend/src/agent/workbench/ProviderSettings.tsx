import { useEffect, useState } from 'react'
import { agentApi } from '../api'
import { useAgent } from '../store'
import { agent3, type CatalogModel, type ProviderCatalogItem } from './api3'
import { CadIcon } from '../../components/CadIcon'
import { ReasoningSwitch } from './ReasoningSwitch'
import { useReasoning } from './reasoning'
import { recoveryFromRequest } from './recovery'
import type { Localize } from './resourcePanel'

export function ProviderSettings({ l }: { l: Localize }) {
  const [catalog, setCatalog] = useState<ProviderCatalogItem[] | null>(null)
  const [loadFailed, setLoadFailed] = useState(false)
  const [selected, setSelected] = useState<string>()
  useEffect(() => {
    let active = true
    void agent3.providers().then(items => { if (active) setCatalog(items) })
      .catch(() => { if (active) setLoadFailed(true) })
    return () => { active = false }
  }, [])
  const provider = catalog?.find(item => item.id === selected) ?? catalog?.find(item => item.active) ?? catalog?.[0]
  if (!provider) return <p className="wb-empty">{loadFailed ? l('加载失败', 'Load failed') : l('加载中…', 'Loading…')}</p>
  return <div className="wb-res-pane">
    <div className="wb-provider-grid" aria-label={l('服务商', 'Providers')}>
      {catalog?.map(item => <button type="button" key={item.id} aria-pressed={provider.id === item.id}
        data-testid={`wb-provider-${item.id}`} data-active={item.active} onClick={() => setSelected(item.id)}>
        {item.active && <span className="wb-thread-dot" title={l('当前服务', 'Active provider')} />}
        {item.id === 'custom' ? l('自定义', 'Custom') : item.id === 'anthropic_compat' ? l('Anthropic 兼容', 'Anthropic compatible') : item.name}
      </button>)}
    </div>
    <ProviderCard provider={provider} key={provider.id} l={l} onSaved={saved => {
      setCatalog(items => items?.map(item => item.id === saved.id ? saved : { ...item, active: !saved.active && item.active }) ?? [saved])
    }} />
  </div>
}

function ProviderCard({ provider, l, onSaved }: {
  provider: ProviderCatalogItem
  l: Localize
  onSaved: (saved: ProviderCatalogItem) => void
}) {
  const [editing, setEditing] = useState(!provider.active && !provider.fixed)
  const [url, setUrl] = useState(provider.base_url)
  const [model, setModel] = useState(provider.default_model)
  const [key, setKey] = useState('')
  const [models, setModels] = useState(provider.models)
  const [listing, setListing] = useState(false)
  const [busy, setBusy] = useState<'fetch' | 'test' | 'save'>()
  const [status, setStatus] = useState<{ text: string; error?: boolean }>()
  const editable = editing && !provider.fixed
  const input = { provider_id: provider.id, base_url: url.trim(), api_key: key.trim() || undefined }
  const select = (value: CatalogModel) => { setModel(value.id); setListing(false) }
  const operate = async (action: 'fetch' | 'test' | 'save') => {
    setBusy(action)
    setStatus(undefined)
    try {
      if (action === 'fetch') {
        const result = await agent3.fetchModels(input)
        setModels(result.models)
        setListing(true)
      } else if (action === 'test') {
        const result = await agent3.testProvider({ ...input, model, reasoning_effort: useReasoning.getState().effort })
        setStatus({ text: `${result.latency_ms} ms${result.via_proxy ? l(' · 代理', ' · Proxy') : ''}` })
      } else {
        const saved = await agent3.saveNamedProvider(provider.id, {
          name: provider.name, kind: provider.kind, enabled: true, activate: true,
          default_model: model.trim(), base_url: input.base_url, api_key: input.api_key, models,
        })
        onSaved(saved)
        setUrl(saved.base_url)
        setModel(saved.default_model)
        setModels(saved.models)
        setKey('')
        setListing(false)
        setEditing(false)
        setStatus({ text: l('已保存', 'Saved') })
        const active = await agentApi.model().catch(() => null)
        if (active) useAgent.setState({ model: active })
      }
    } catch (error) {
      setStatus({ error: true, text: recoveryFromRequest(error, l)?.title ?? l('操作失败', 'Action failed') })
    } finally {
      setBusy(undefined)
    }
  }
  return <section className="wb-config-card" data-testid="provider-card">
    <header className="wb-res-section-head">
      <b>{provider.name}</b>
      {provider.fixed && <span className="wb-badge locked"><CadIcon name="lock" />{l('部署固定', 'Deployment managed')}</span>}
      {!provider.fixed && <button type="button" className="wb-ghost" data-testid="provider-edit" aria-expanded={editing}
        onClick={() => {
          setEditing(!editing); setStatus(undefined); setListing(false)
          setUrl(provider.base_url); setModel(provider.default_model); setKey(''); setModels(provider.models)
        }}>{editing ? l('收起', 'Close') : l('编辑', 'Edit')}</button>}
    </header>
    <label className="wb-config-field"><span>Base URL</span><input data-testid="provider-base" value={url}
      readOnly={!editable} spellCheck={false} onChange={event => setUrl(event.target.value)} /></label>
    <label className="wb-config-field"><span>API Key</span><input data-testid="provider-key" type="password"
      value={key} readOnly={!editable} autoComplete="off" placeholder={provider.key_hint || (provider.key_present ? '••••' : '')}
      onChange={event => setKey(event.target.value)} /></label>
    <div className="wb-config-line">
      <label className="wb-config-field"><span>{l('模型名', 'Model')}</span><input data-testid="provider-model"
        value={model} readOnly={!editable} onChange={event => setModel(event.target.value)} /></label>
      <button type="button" className="wb-ghost" data-testid="provider-fetch" disabled={!!busy || !editable || !url.trim()}
        onClick={() => void operate('fetch')}>{busy === 'fetch' ? l('拉取中…', 'Fetching…') : l('拉取模型', 'Fetch models')}</button>
    </div>
    {editable && !listing && models.length > 0 && <button type="button" className="wb-ghost wb-model-list-toggle"
      onClick={() => setListing(true)}>{l('模型目录', 'Model catalog')}</button>}
    {editable && listing && <div className="wb-provider-models" aria-label={l('模型目录', 'Model catalog')}>
      {models.map(item => <button type="button" key={item.id} aria-pressed={model === item.id} onClick={() => select(item)}>
        <span>{item.label}</span><span>{item.capabilities.map(capability =>
          <small className="wb-badge" key={capability}>{capability}</small>)}</span>
      </button>)}
      {models.length === 0 && <span className="wb-empty">{l('暂无模型', 'No models')}</span>}
    </div>}
    <div className="wb-config-actions">
      <ReasoningSwitch l={l} />
      <span className="wb-head-spacer" />
      <button type="button" className="wb-ghost" data-testid="provider-test" disabled={!!busy || !url.trim() || !model.trim() || (provider.fixed && !provider.active)}
        onClick={() => void operate('test')}>{busy === 'test' ? l('测试中…', 'Testing…') : l('测试', 'Test')}</button>
      {editable && <button type="button" className="wb-primary" data-testid="provider-save"
        disabled={!!busy || !url.trim() || !model.trim()} onClick={() => void operate('save')}>{l('保存', 'Save')}</button>}
    </div>
    {status && <span className={status.error ? 'wb-form-error' : 'wb-settings-status'} role="status">{status.text}</span>}
  </section>
}
