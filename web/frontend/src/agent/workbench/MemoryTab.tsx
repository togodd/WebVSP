import { useState } from 'react'
import { agent3, type A3Memory, type MemoryKind } from './api3'
import { groupMemory, memoryKindLabel, type Localize } from './resourcePanel'
import type { AgentThreadController } from './useAgentThread'

const kinds: readonly MemoryKind[] = ['preference', 'decision', 'assumption', 'fact']

function KindPicker({ l, value, change }: { l: Localize; value: MemoryKind; change: (kind: MemoryKind) => void }) {
  return <select value={value} aria-label={l('记忆类型', 'Memory kind')}
    onChange={event => change(event.target.value as MemoryKind)}>
    {kinds.map(kind => <option key={kind} value={kind}>{memoryKindLabel(kind, l)}</option>)}
  </select>
}

function ProposedMemory({ item, l, refresh }: { item: A3Memory; l: Localize; refresh: () => Promise<void> }) {
  const [text, setText] = useState(item.text)
  const [kind, setKind] = useState(kinds.find(value => value === item.kind) ?? 'preference')
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const decide = async (approved: boolean) => {
    setBusy(true)
    setFailed(false)
    try {
      await agent3.decideMemory(item.id, approved, approved ? { text: text.trim(), kind } : undefined)
      await refresh()
    } catch {
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }
  return <li className="wb-memory-proposal">
    <div className="wb-config-actions"><KindPicker l={l} value={kind} change={setKind} />
      {item.source_thread_title && <span className="wb-memory-source" title={item.source_thread_title}>
        {l(`来自「${item.source_thread_title}」`, `From “${item.source_thread_title}”`)}
      </span>}
    </div>
    <textarea data-testid="wb-memory-proposal-text" value={text} rows={2} maxLength={1000}
      aria-label={l('记忆正文', 'Memory text')} onChange={event => setText(event.target.value)} />
    <div className="wb-actions">
      <button type="button" className="wb-primary" data-testid="wb-memory-approve" disabled={busy || !text.trim()}
        onClick={() => void decide(true)}>{l('批准', 'Approve')}</button>
      <button type="button" className="wb-ghost" disabled={busy} onClick={() => void decide(false)}>{l('忽略', 'Ignore')}</button>
      {failed && <span className="wb-form-error" role="status">{l('操作失败', 'Action failed')}</span>}
    </div>
  </li>
}

export function MemoryTab({ controller }: { controller: AgentThreadController }) {
  const { projectId, thread, l, resource, refreshMemory } = controller
  const [kind, setKind] = useState<MemoryKind>('preference')
  const [text, setText] = useState('')
  const [saving, setSaving] = useState(false)
  const [extracting, setExtracting] = useState(false)
  const [status, setStatus] = useState('')
  const groups = groupMemory(resource.memory)
  const add = async () => {
    if (!projectId || !text.trim() || saving) return
    setSaving(true)
    setStatus('')
    try {
      await agent3.addMemory(projectId, kind, text.trim())
      setText('')
      await refreshMemory()
    } catch {
      setStatus(l('添加失败', 'Add failed'))
    } finally {
      setSaving(false)
    }
  }
  const extract = async () => {
    if (!thread || extracting) return
    setExtracting(true)
    setStatus('')
    try {
      const { created } = await agent3.extractMemory(thread.id)
      setStatus(created.length ? l(`已提炼 ${created.length} 条`, `Extracted ${created.length}`) : l('暂无新记忆', 'No new memory'))
      await refreshMemory()
    } catch {
      setStatus(l('提炼失败', 'Extraction failed'))
    } finally {
      setExtracting(false)
    }
  }
  return <div className="wb-res-pane" data-testid="memory-tab">
    <form className="wb-memory-form" data-testid="memory-add-form" onSubmit={event => {
      event.preventDefault(); void add()
    }}>
      <KindPicker l={l} value={kind} change={setKind} />
      <input value={text} maxLength={1000} data-testid="wb-memory-input" aria-label={l('长期偏好或约束', 'Long-term preference or constraint')}
        placeholder={l('输入长期偏好或约束…', 'Add a long-term preference or constraint…')}
        onChange={event => setText(event.target.value)} />
      <button className="wb-primary" type="submit" data-testid="wb-memory-add" disabled={!text.trim() || saving}>{l('添加', 'Add')}</button>
    </form>
    <section className="wb-res-section" data-testid="memory-proposed">
      <header className="wb-res-section-head">
        <b>{l('待批准 · AI 提炼', 'Pending · AI extracted')}{groups.proposed.length > 0 && ` · ${groups.proposed.length}`}</b>
        <button type="button" className="wb-ghost" data-testid="wb-memory-extract" disabled={!thread || extracting}
          onClick={() => void extract()}>{extracting ? l('提炼中…', 'Extracting…') : l('从当前会话提炼', 'Extract from thread')}</button>
      </header>
      {status && <span role="status" className="wb-note">{status}</span>}
      {groups.proposed.length > 0 && <ul className="wb-list">{groups.proposed.map(item =>
        <ProposedMemory key={item.id} item={item} l={l} refresh={refreshMemory} />)}</ul>}
    </section>
    <section className="wb-res-section" data-testid="memory-active">
      <header className="wb-res-section-head"><b>{l('已生效记忆', 'Active memory')}</b>
        <span className="wb-note">{groups.approved.length}</span></header>
      <ul className="wb-list">{groups.approved.map(item => <li key={item.id}>
        <span className="wb-memory-kind">{memoryKindLabel(item.kind, l)}</span>
        <p>{item.text}</p>
        <button type="button" className="wb-ghost" onClick={() => {
          void agent3.forgetMemory(item.id).then(refreshMemory).catch(() => setStatus(l('操作失败', 'Action failed')))
        }}>{l('忘记', 'Forget')}</button>
      </li>)}
        {groups.approved.length === 0 && <li className="wb-empty">{l('暂无记忆', 'No memory')}</li>}
      </ul>
    </section>
    {groups.history.length > 0 && <details className="wb-res-collapse">
      <summary>{l('历史', 'History')} · {groups.history.length}</summary>
      <ul className="wb-list wb-res-collapse-body">{groups.history.map(item => <li key={item.id}>
        <span className="wb-memory-kind">{memoryKindLabel(item.kind, l)}</span><p>{item.text}</p>
      </li>)}</ul>
    </details>}
  </div>
}
