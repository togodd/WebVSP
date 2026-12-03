import { useState } from 'react'
import { agent3 } from './api3'
import { groupMemory, memoryKindLabel } from './resourcePanel'
import type { AgentThreadController } from './useAgentThread'

const KINDS = ['preference', 'decision', 'assumption', 'fact'] as const

export function MemoryTab({ controller }: { controller: AgentThreadController }) {
  const { projectId, l, setError, resource, refreshResources } = controller
  const [kind, setKind] = useState<(typeof KINDS)[number]>('preference')
  const [text, setText] = useState('')
  const [saving, setSaving] = useState(false)
  const groups = groupMemory(resource.memory)
  const add = async () => {
    if (!projectId || !text.trim() || saving) return
    setSaving(true)
    try {
      await agent3.addMemory(projectId, kind, text.trim())
      setText('')
      await refreshResources()
    } catch (caught) {
      setError(String(caught))
    } finally {
      setSaving(false)
    }
  }
  const decide = async (id: string, approved: boolean) => {
    await agent3.decideMemory(id, approved).catch((caught) => setError(String(caught)))
    await refreshResources()
  }
  const forget = async (id: string) => {
    await agent3.forgetMemory(id).catch((caught) => setError(String(caught)))
    await refreshResources()
  }
  return (
    <div className="wb-res-pane" data-testid="memory-tab">
      <form className="wb-memory-form" data-testid="memory-add-form" onSubmit={(event) => {
        event.preventDefault()
        void add()
      }}>
        <div className="wb-memory-form-row">
          <select
            value={kind}
            aria-label={l('记忆类型', 'Memory kind')}
            onChange={(event) => setKind(event.target.value as (typeof KINDS)[number])}
          >
            {KINDS.map((value) => (
              <option key={value} value={value}>
                {memoryKindLabel(value, l)}
              </option>
            ))}
          </select>
          <button className="wb-primary" type="submit" data-testid="wb-memory-add" disabled={!text.trim() || saving}>
            {saving ? l('添加中…', 'Adding…') : l('添加记忆', 'Add memory')}
          </button>
        </div>
        <textarea
          value={text}
          onChange={(event) => setText(event.target.value)}
          rows={2}
          maxLength={1000}
          placeholder={l('例如：默认使用 SI 单位，巡航高度 1500m，优先使用 NACA 4 位翼型',
            'e.g. Use SI units, cruise at 1500 m, prefer NACA 4-digit airfoils')}
        />
      </form>

      {groups.proposed.length > 0 && (
        <section className="wb-res-section wb-memory-proposed" data-testid="memory-proposed">
          <div className="wb-res-section-head">
            <b>{l('Agent 建议记住以下内容', 'The agent suggests remembering')}</b>
            <span className="wb-note">{groups.proposed.length}</span>
          </div>
          <ul className="wb-list">
            {groups.proposed.map((item) => (
              <li key={item.id}>
                <span className="wb-memory-kind">{memoryKindLabel(item.kind, l)}</span>
                <p>{item.text}</p>
                <div className="wb-actions">
                  <button className="wb-primary" onClick={() => void decide(item.id, true)}>
                    {l('采纳', 'Accept')}
                  </button>
                  <button className="wb-ghost" onClick={() => void decide(item.id, false)}>
                    {l('忽略', 'Ignore')}
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="wb-res-section" data-testid="memory-active">
        <div className="wb-res-section-head">
          <b>{l('已生效记忆', 'Active memory')}</b>
          <span className="wb-note">{groups.approved.length}</span>
        </div>
        <ul className="wb-list">
          {groups.approved.map((item) => (
            <li key={item.id}>
              <span className="wb-memory-kind">{memoryKindLabel(item.kind, l)}</span>
              <p>{item.text}</p>
              <button className="wb-ghost" onClick={() => void forget(item.id)}>
                {l('忘记', 'Forget')}
              </button>
            </li>
          ))}
          {!groups.approved.length && (
            <li className="wb-empty">
              {l('还没有已生效记忆。添加一条工程偏好，下一轮对话就会遵守。',
                'No active memory yet. Add an engineering preference and the next turn will use it.')}
            </li>
          )}
        </ul>
      </section>

      {groups.history.length > 0 && (
        <details className="wb-res-collapse">
          <summary>{l(`已忽略 / 已遗忘 (${groups.history.length})`, `Ignored / forgotten (${groups.history.length})`)}</summary>
          <ul className="wb-list wb-res-collapse-body">
            {groups.history.map((item) => (
              <li key={item.id}>
                <span className="wb-memory-kind">{memoryKindLabel(item.kind, l)}</span>
                <p>{item.text}</p>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  )
}
