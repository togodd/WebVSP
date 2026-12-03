import { agent3 } from './api3'
import { ProviderSettings } from './ProviderSettings'
import { toolStage } from './toolTrail'
import type { AgentThreadController } from './useAgentThread'

export function SettingsTab({ controller }: { controller: AgentThreadController }) {
  const { l, projectId, setError, grants, refreshResources } = controller
  return (
    <div className="wb-res-pane" data-testid="settings-tab">
      <ProviderSettings l={l} onError={setError} />
      <section className="wb-res-section" data-testid="grants-card">
        <div className="wb-res-section-head">
          <div>
            <b>{l('工具授权管理', 'Tool grants')}</b>
            <p className="wb-note">
              {l('以下工具已授权自动执行，无需再次弹窗确认。可随时撤销。',
                'These tools run without another confirmation. Revoke them at any time.')}
            </p>
          </div>
          <span className="wb-note">{grants.length}</span>
        </div>
        <ul className="wb-list">
          {grants.map((grant) => (
            <li key={grant.id} className="wb-grant-row">
              <div>
                <b>{toolStage(grant.tool, l)}</b>
                <span className="wb-skill-id">{grant.tool}</span>
              </div>
              <div className="wb-grant-actions">
                <span className="wb-badge">
                  {grant.scope === 'thread' ? l('单会话', 'Thread') : l('当前项目', 'Project')}
                </span>
                <button
                  className="wb-ghost"
                  onClick={async () => {
                    if (!projectId) return
                    try {
                      await agent3.revokeGrant(grant.id)
                      await refreshResources()
                    } catch (caught) {
                      setError(String(caught))
                    }
                  }}
                >
                  {l('撤销', 'Revoke')}
                </button>
              </div>
            </li>
          ))}
          {!grants.length && (
            <li className="wb-empty">
              {l('当前没有持久化授权，所有写操作都会先向你确认。',
                'No persistent grants. Every write will ask for confirmation first.')}
            </li>
          )}
        </ul>
      </section>
    </div>
  )
}
