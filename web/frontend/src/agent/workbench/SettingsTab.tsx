import { EmbedderSettings } from './EmbedderSettings'
import { PermissionSettings } from './PermissionSettings'
import { ProviderSettings } from './ProviderSettings'
import type { AgentThreadController } from './useAgentThread'

export function SettingsTab({ controller }: { controller: AgentThreadController }) {
  const { l, settingsTab, setSettingsTab, projectId } = controller
  const tabs = [['llm', l('模型服务', 'Model services')], ['embedder', l('嵌入模型', 'Embeddings')],
    ['permissions', l('工具权限', 'Tool permissions')]] as const
  return <>
    <div className="wb-resnav" role="tablist" aria-label={l('设置', 'Settings')} data-testid="settings-tab">
      {tabs.map(([id, label]) => <button key={id} type="button" role="tab" aria-selected={settingsTab === id}
        className={settingsTab === id ? 'is-active' : ''} data-testid={`wb-settings-${id}`}
        onClick={() => setSettingsTab(id)}>{label}</button>)}
    </div>
    <div className="wb-resource">
      {settingsTab === 'llm' && <ProviderSettings l={l} />}
      {settingsTab === 'embedder' && <EmbedderSettings l={l} />}
      {settingsTab === 'permissions' && <PermissionSettings controller={controller} key={projectId} />}
    </div>
  </>
}
