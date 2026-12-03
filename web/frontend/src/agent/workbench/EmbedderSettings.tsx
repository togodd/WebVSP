import { useEffect, useState } from 'react'
import { agent3, type EmbedderConfig, type EmbedderDraft, type EmbedderMode } from './api3'
import type { Localize } from './resourcePanel'

const modes = [
  ['openai_compat', 'OpenAI 兼容 API', 'OpenAI-compatible API'],
  ['ollama', '本地 Ollama', 'Local Ollama'],
  ['lexical', '离线全文检索', 'Offline text search'],
] as const

function draftFrom(config: EmbedderConfig): EmbedderDraft {
  return { mode: config.mode, base_url: config.base_url, model: config.model, dim: config.dim }
}

export function EmbedderSettings({ l }: { l: Localize }) {
  const [config, setConfig] = useState<EmbedderConfig>()
  const [draft, setDraft] = useState<EmbedderDraft>()
  const [busy, setBusy] = useState<'probe' | 'save' | 'reindex'>()
  const [status, setStatus] = useState<{ text: string; error?: boolean }>()
  const [failed, setFailed] = useState(false)
  const [reindex, setReindex] = useState(false)
  useEffect(() => {
    let active = true
    void agent3.embedderConfig().then(value => {
      if (active) { setConfig(value); setDraft(draftFrom(value)) }
    }).catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [])
  if (!draft || !config) return <p className="wb-empty">{failed ? l('加载失败', 'Load failed') : l('加载中…', 'Loading…')}</p>
  const patch = (value: Partial<EmbedderDraft>) => {
    setDraft({ ...draft, dim: undefined, ...value })
    setStatus(undefined)
  }
  const operate = async (action: typeof busy) => {
    setBusy(action)
    setStatus(undefined)
    try {
      if (action === 'probe') {
        const result = await agent3.testEmbedder(draft)
        setDraft({ ...draft, dim: result.dim })
        setStatus({ text: `${result.dim}d · ${result.latency_ms} ms` })
      } else if (action === 'save') {
        const saved = await agent3.saveEmbedder(draft)
        setConfig(saved)
        setDraft(draftFrom(saved))
        setReindex(Boolean(saved.reindex_recommended))
        setStatus({ text: l('已应用', 'Applied') })
      } else {
        const result = await agent3.reindex()
        setReindex(false)
        setStatus({ text: l(`${result.chunks} 个片段`, `${result.chunks} chunks`) })
      }
    } catch {
      setStatus({ error: true, text: l('操作失败', 'Action failed') })
    } finally {
      setBusy(undefined)
    }
  }
  const canApply = draft.mode === 'lexical' || (draft.base_url.trim() && draft.model.trim())
  return <section className="wb-config-card" data-testid="embedder-settings">
    <label className="wb-config-field"><span>{l('检索模式', 'Retrieval mode')}</span>
      <select data-testid="wb-embed-mode" value={draft.mode} disabled={!!busy} onChange={event => {
        const mode = event.target.value as EmbedderMode
        setDraft(mode === config.mode ? draftFrom(config) : {
          mode, base_url: mode === 'ollama' ? 'http://127.0.0.1:11434' : '', model: mode === 'ollama' ? 'bge-m3' : '',
        })
        setStatus(undefined)
      }}>{modes.map(([value, zh, en]) => <option key={value} value={value}>{l(zh, en)}</option>)}</select>
    </label>
    {draft.mode !== 'lexical' && <>
      <label className="wb-config-field"><span>Base URL</span><input value={draft.base_url} disabled={!!busy}
        onChange={event => patch({ base_url: event.target.value })} /></label>
      {draft.mode === 'openai_compat' && <label className="wb-config-field"><span>API Key</span>
        <input type="password" autoComplete="off" value={draft.api_key ?? ''} disabled={!!busy}
          placeholder={config.mode === draft.mode ? config.key_hint : ''} onChange={event => patch({ api_key: event.target.value })} />
      </label>}
      <label className="wb-config-field"><span>{l('模型名', 'Model')}</span><input value={draft.model} disabled={!!busy}
        onChange={event => patch({ model: event.target.value })} /></label>
    </>}
    <div className="wb-config-actions">
      <button type="button" className="wb-ghost" data-testid="wb-embed-probe" disabled={!!busy || !canApply}
        onClick={() => void operate('probe')}>{busy === 'probe' ? l('检测中…', 'Probing…') : l('检测维度', 'Probe dimensions')}</button>
      <span className="wb-head-spacer" />
      <button type="button" className="wb-ghost" data-testid="wb-embed-reindex" data-reindex={reindex} disabled={!!busy}
        onClick={() => void operate('reindex')}>{l('重建索引', 'Rebuild index')}</button>
      <button type="button" className="wb-primary" data-testid="wb-embed-save" disabled={!!busy || !canApply}
        onClick={() => void operate('save')}>{l('应用', 'Apply')}</button>
    </div>
    {status && <span className={status.error ? 'wb-form-error' : 'wb-settings-status'} role="status">{status.text}</span>}
  </section>
}
