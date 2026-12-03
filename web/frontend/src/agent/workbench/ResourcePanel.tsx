import { KnowledgeTab } from './KnowledgeTab'
import { MemoryTab } from './MemoryTab'
import { SettingsTab } from './SettingsTab'
import { SkillsTab } from './SkillsTab'
import type { AgentThreadController } from './useAgentThread'

export function ResourcePanel({ controller }: { controller: AgentThreadController }) {
  const { l, resourceTab, setResourceTab, proposedCount } = controller
  const tabs = [
    ['knowledge', l('知识库', 'Knowledge')],
    ['skills', 'Skills'],
    ['memory', l('记忆', 'Memory')],
    ['provider', l('设置', 'Settings')],
  ] as const
  return (
    <>
      <div className="wb-resnav" role="tablist" aria-label={l('资源分类', 'Resource types')}>
        {tabs.map(([id, label]) => (
          <button
            key={id}
            role="tab"
            aria-selected={resourceTab === id}
            className={resourceTab === id ? 'is-active' : ''}
            data-testid={`wb-res-${id}`}
            onClick={() => setResourceTab(id)}
          >
            {label}
            {id === 'memory' && proposedCount > 0 && (
              <span className="wb-tab-count" aria-label={`${proposedCount} proposed`}>{proposedCount}</span>
            )}
          </button>
        ))}
      </div>
      <div className="wb-resource">
        {resourceTab === 'knowledge' && <KnowledgeTab controller={controller} />}
        {resourceTab === 'skills' && <SkillsTab controller={controller} />}
        {resourceTab === 'memory' && <MemoryTab controller={controller} />}
        {resourceTab === 'provider' && <SettingsTab controller={controller} />}
      </div>
    </>
  )
}
