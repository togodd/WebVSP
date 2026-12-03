/**
 * One persisted model connection: card, inline editor, model catalog and the
 * knowledge embedder. The key never comes back from the server; the field shows a
 * hint and an empty value means "keep the saved key".
 */
import { useCallback, useEffect, useState } from 'react'
import { agentApi } from '../api'
import { useAgent } from '../store'
import { agent3, type ProviderDraft, type ProviderInfo } from './api3'
import { ReasoningSwitch } from './ReasoningSwitch'
import { useReasoning } from './reasoning'
import { recoveryFromRequest } from './recovery'

type Localize = (chinese: string, english: string) => string

const RETRY_LABELS: Record<ProviderDraft['retry'], [string, string]> = {
  default: ['默认（只读工具瞬时错误重试 2 次）', 'Default (2 retries for transient read failures)'],
  never: ['不重试', 'Never retry'],
  always: ['总是重试（所有只读工具）', 'Always retry (all read tools)'],
}

const emptyDraft = (info: ProviderInfo): ProviderDraft => ({
  base_url: info.base_url,
  model: info.model,
  retry: info.retry,
  models: info.models.map(({ id, label }) => ({ id, label })),
})

export function ProviderSettings({ l, projectId, onError }: { l: Localize; projectId?: string | null; onError?: (message: string) => void }) {
  const [info, setInfo] = useState<ProviderInfo | null>(null)
  const [draft, setDraft] = useState<ProviderDraft | null>(null)
  const [editing, setEditing] = useState(false)
  const [apiKey, setApiKey] = useState('')
  const [testing, setTesting] = useState(false)
  const [saving, setSaving] = useState(false)
  const [test, setTest] = useState<{ ok: boolean; text: string } | null>(null)
  const [saved, setSaved] = useState(false)
  const [embedder, setEmbedder] = useState<{ provider: string; dim: number } | null>(null)
  const [reindexing, setReindexing] = useState(false)

  const load = useCallback(async () => {
    try {
      const next = await agent3.provider()
      setInfo(next)
      setDraft(emptyDraft(next))
      setEmbedder(await agent3.embedder().catch(() => null))
    } catch (error) {
      onError?.(error instanceof Error ? error.message : String(error))
    }
  }, [onError])

  useEffect(() => { void load() }, [load])

  const patch = (values: Partial<ProviderDraft>) => setDraft((current) => current ? { ...current, ...values } : current)

  async function runTest() {
    if (!draft || !info || testing) return
    setTesting(true)
    setTest(null)
    try {
      const reasoning_effort = useReasoning.getState().effort
      const target = editing && !info.fixed ? { base_url: draft.base_url, model: draft.model, api_key: apiKey || undefined } : {}
      const result = await agent3.testProvider({ ...target, reasoning_effort })
      setTest({ ok: true, text: `${l('已连接', 'Connected')} · ${Math.round(result.latency_ms)} ms · ${result.model} · ${result.reasoning_effort}${result.via_proxy ? l(' · 经代理', ' · via proxy') : ''}` })
    } catch (error) {
      const recovery = recoveryFromRequest(error, l)
      setTest({ ok: false, text: recovery ? `${recovery.title} · ${recovery.message}` : (error instanceof Error ? error.message : String(error)) })
    } finally {
      setTesting(false)
    }
  }

  async function save() {
    if (!draft || saving) return
    setSaving(true)
    try {
      const next = await agent3.saveProvider({ ...draft, api_key: apiKey || undefined })
      setInfo(next)
      setDraft(emptyDraft(next))
      setApiKey('')
      setEditing(false)
      setSaved(true)
      setTest(null)
      // The header badge and the composer's model chip read the agent store.
      const active = await agentApi.model().catch(() => null)
      if (active) useAgent.setState({ model: active })
    } catch (error) {
      setTest({ ok: false, text: error instanceof Error ? error.message : String(error) })
    } finally {
      setSaving(false)
    }
  }

  async function reindex() {
    if (reindexing) return
    setReindexing(true)
    try {
      await agent3.reindex(projectId ?? undefined)
      setEmbedder(await agent3.embedder().catch(() => null))
    } catch (error) {
      onError?.(error instanceof Error ? error.message : String(error))
    } finally {
      setReindexing(false)
    }
  }

  if (!info || !draft) return <p className="wb-empty">{l('正在读取模型连接…', 'Reading the model connection…')}</p>

  const status = info.configured ? l('已配置', 'Configured') : l('未配置', 'Not configured')
  return <div className="pp">
    <div className="pp-head">
      <h3>{l('模型连接', 'Model connection')}</h3>
      {saved && <span className="pp-saved" role="status">{l('已保存', 'Saved')}</span>}
    </div>
    <p className="pp-note">{l('用于对话与工具调用。保存后会写进 Agent 数据目录，重启仍生效。',
      'Used for chat and tool calls. Saved in the agent data directory and applied after a restart.')}</p>

    <section className={`pp-card${editing ? ' is-editing' : ''}`} data-testid="provider-card">
      <div className="pp-card-head">
        <span className={`pp-dot${info.configured ? ' on' : ''}`} aria-hidden="true" />
        <div className="pp-card-title">
          <b>{info.model}</b>
          <span className="pp-muted">{status}{info.fixed ? l(' · 部署固定', ' · Deployment managed') : ''}{info.persisted ? ` · ${l('已持久化', 'persisted')}` : ''}</span>
        </div>
        {!info.fixed && <button type="button" className="wb-ghost" data-testid="provider-edit"
          aria-expanded={editing} onClick={() => { setEditing((value) => !value); setTest(null) }}>
          {editing ? l('收起', 'Close') : l('编辑', 'Edit')}
        </button>}
      </div>
      <p className="pp-card-meta">{info.base_url}</p>
      <div className="pp-test-row">
        <ReasoningSwitch l={l} />
        <button type="button" className="wb-ghost" data-testid="provider-test" disabled={testing} onClick={() => void runTest()}>
          {testing ? l('检测中…', 'Testing…') : l('检测连接', 'Test connection')}
        </button>
        {test && <span className={`pp-test ${test.ok ? 'ok' : 'bad'}`} role="status">{test.text}</span>}
      </div>
    </section>

    {editing && <section className="pp-editor" aria-label={l('编辑连接', 'Edit connection')}>
      <label className="pp-field">
        <span>{l('API Key', 'API key')}
          <i className="pp-hint" title={l('Key 只保存在后端数据目录；页面只显示掩码与后四位。',
            'The key stays in the agent data directory; the page only shows a mask and the last four characters.')}>?</i>
        </span>
        <input type="password" value={apiKey} autoComplete="off" data-testid="provider-key"
          placeholder={info.key_present ? `${l('已保存', 'Saved')} ${info.key_hint} · ${l('留空则不修改', 'leave empty to keep')}` : 'sk-…'}
          onChange={(event) => setApiKey(event.target.value)} />
      </label>
      <p className="pp-hint-line">{info.key_present
        ? l('留空表示沿用已保存的 Key，仅修改其他设置。', 'Leave empty to keep the saved key and change other settings.')
        : l('首次保存需要填写 Key。', 'A key is required for the first save.')}</p>

      <label className="pp-field">
        <span>Base URL</span>
        <input value={draft.base_url} data-testid="provider-base" spellCheck={false}
          onChange={(event) => patch({ base_url: event.target.value })} />
      </label>

      <label className="pp-field">
        <span>{l('重试策略', 'Retry policy')}</span>
        <select value={draft.retry} data-testid="provider-retry"
          onChange={(event) => patch({ retry: event.target.value as ProviderDraft['retry'] })}>
          {(Object.keys(RETRY_LABELS) as ProviderDraft['retry'][]).map((key) =>
            <option key={key} value={key}>{l(...RETRY_LABELS[key])}</option>)}
        </select>
      </label>
      <p className="pp-hint-line">{l('只对只读工具重试；写操作与结果未知的操作永不自动重试。',
        'Only read tools retry. Writes and unknown outcomes are never retried.')}</p>

      <div className="pp-models-head">
        <span>{l('模型目录', 'Model catalog')}</span>
        <button type="button" className="wb-ghost" data-testid="provider-add-model"
          onClick={() => patch({ models: [...draft.models, { id: '', label: '' }] })}>
          + {l('添加模型', 'Add model')}
        </button>
      </div>
      <ul className="pp-models">
        {draft.models.map((model, index) => <li key={index} className={model.id === draft.model ? 'is-default' : ''}>
          <input type="radio" name="provider-default-model" checked={model.id === draft.model}
            aria-label={l(`将 ${model.id || '新模型'} 设为默认`, `Use ${model.id || 'new model'} as default`)}
            onChange={() => model.id && patch({ model: model.id })} />
          <input className="pp-model-id" value={model.id} placeholder="model-id" spellCheck={false}
            aria-label={l('模型 ID', 'Model id')}
            onChange={(event) => patch({ models: draft.models.map((item, at) => at === index ? { ...item, id: event.target.value } : item) })} />
          <input className="pp-model-label" value={model.label} placeholder={l('显示名（可选）', 'Label (optional)')}
            aria-label={l('显示名', 'Label')}
            onChange={(event) => patch({ models: draft.models.map((item, at) => at === index ? { ...item, label: event.target.value } : item) })} />
          <button type="button" className="wb-ghost" aria-label={l('删除模型', 'Remove model')}
            disabled={draft.models.length === 1}
            onClick={() => patch({ models: draft.models.filter((_, at) => at !== index) })}>×</button>
        </li>)}
      </ul>

      <div className="pp-actions">
        <button type="button" className="wb-ghost" onClick={() => { setEditing(false); setDraft(emptyDraft(info)); setApiKey(''); setTest(null) }}>
          {l('取消', 'Cancel')}
        </button>
        <button type="button" className="wb-primary" data-testid="provider-save" disabled={saving} onClick={() => void save()}>
          {saving ? l('保存中…', 'Saving…') : l('保存并应用', 'Save and apply')}
        </button>
      </div>
    </section>}

    <section className="pp-card" data-testid="embedder-card">
      <div className="pp-card-head">
        <span className={`pp-dot${embedder ? ' on' : ''}`} aria-hidden="true" />
        <div className="pp-card-title">
          <b>{l('知识库嵌入', 'Knowledge embeddings')}</b>
          <span className="pp-muted">{embedder ? `${embedder.provider} · ${embedder.dim}d` : l('不可用', 'Unavailable')}</span>
        </div>
        <button type="button" className="wb-ghost" disabled={reindexing} onClick={() => void reindex()}>
          {reindexing ? l('重建中…', 'Reindexing…') : l('重建索引', 'Reindex')}
        </button>
      </div>
      <p className="pp-card-meta">{l('嵌入服务不可用时回退全文检索，不会删除已有向量。',
        'Falls back to full-text search if the embedder is unavailable; stored vectors are kept.')}</p>
    </section>
  </div>
}
