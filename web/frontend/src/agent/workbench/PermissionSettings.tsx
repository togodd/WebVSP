import { useEffect, useState } from 'react'
import { agent3, type PermissionDomain, type PermissionPolicy, type PolicyChoice } from './api3'
import { CadIcon } from '../../components/CadIcon'
import { toolStage } from './toolTrail'
import type { AgentThreadController } from './useAgentThread'

const choices: Record<PermissionDomain, readonly PolicyChoice[]> = {
  readonly_compute: ['allow'],
  isolated_modeling: ['allow', 'ask'],
  workspace_write: ['allow', 'ask', 'deny'],
  live_model_edit: ['allow', 'ask', 'deny'],
}
const labels = { allow: ['自动', 'Auto'], ask: ['询问', 'Ask'], deny: ['禁止', 'Deny'] } as const

export function PermissionSettings({ controller }: { controller: AgentThreadController }) {
  const { projectId, l, grants, refreshResources } = controller
  const [policy, setPolicy] = useState<PermissionPolicy>()
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    if (!projectId) return
    let active = true
    void agent3.permissions(projectId).then(value => { if (active) setPolicy(value) })
      .catch(() => { if (active) setFailed(true) })
    return () => { active = false }
  }, [projectId])
  if (!policy || policy.project_id !== projectId) return <p className="wb-empty">{failed ? l('加载失败', 'Load failed') : l('加载中…', 'Loading…')}</p>
  const change = async (domain?: PermissionDomain, choice?: PolicyChoice) => {
    if (!projectId) return
    setBusy(true)
    setFailed(false)
    try {
      const { readonly_compute, isolated_modeling, workspace_write, live_model_edit } = policy
      setPolicy(domain && choice ? await agent3.savePermissions({
        project_id: projectId, readonly_compute, isolated_modeling, workspace_write, live_model_edit, [domain]: choice,
      }) : await agent3.resetPermissions(projectId))
    } catch {
      setFailed(true)
    } finally {
      setBusy(false)
    }
  }
  return <section className="wb-res-pane" data-testid="permission-settings">
    {(Object.keys(choices) as PermissionDomain[]).map(domain => {
      const copy = policy.domains[domain]
      return <div className="wb-permission-row" key={domain} title={l(copy.capabilities.zh.join(' · '), copy.capabilities.en.join(' · '))}
        data-testid={`wb-permission-${domain}`}>
        <b>{l(copy.zh, copy.en)}</b>
        <div className="wb-cad-seg" role="group" aria-label={l(copy.zh, copy.en)}>
          {choices[domain].map(choice => <button type="button" key={choice} aria-pressed={policy[domain] === choice}
            disabled={busy || domain === 'readonly_compute'} onClick={() => void change(domain, choice)}>
            {domain === 'readonly_compute' && <CadIcon name="lock" />}{l(labels[choice][0], labels[choice][1])}
          </button>)}
        </div>
      </div>
    })}
    {grants.length > 0 && <details className="wb-res-collapse" data-testid="grants-card">
      <summary>{l('历史授权', 'Legacy grants')} · {grants.length}</summary>
      <ul className="wb-list wb-res-collapse-body">
        {grants.map(grant => <li key={grant.id} className="wb-grant-row">
          <b>{toolStage(grant.tool, l)}</b><button type="button" className="wb-ghost" onClick={() => {
            void agent3.revokeGrant(grant.id).then(refreshResources).catch(() => setFailed(true))
          }}>{l('撤销', 'Revoke')}</button>
        </li>)}
      </ul>
    </details>}
    <div className="wb-config-actions"><span className="wb-head-spacer" />
      {failed && <span className="wb-form-error" role="status">{l('操作失败', 'Action failed')}</span>}
      <button type="button" className="wb-ghost" data-testid="wb-permissions-reset" disabled={busy}
        onClick={() => void change()}>{l('重置默认', 'Reset defaults')}</button>
    </div>
  </section>
}
