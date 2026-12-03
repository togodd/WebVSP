import { useState } from 'react'
import type { Recovery } from './recovery'

export function ErrorRecoveryCard({ recovery, l, onAction, onActivity }: {
  recovery: Recovery
  l: (cn: string, en: string) => string
  onAction: (recovery: Recovery) => void
  onActivity: () => void
}) {
  const [reconnectRequested, setReconnectRequested] = useState(false)
  const labels: Record<Recovery['action'], [string, string]> = {
    vlm: ['切换 VLM 模式重算', 'Retry with VLM'],
    retry: ['预填重试建议', 'Prepare retry'],
    provider: ['打开模型设置', 'Open Provider settings'],
    reconnect: ['重新连接浏览器引擎', 'Reconnect browser engine'],
    standard: ['切换标准档并缩小范围', 'Use Standard and narrow the scope'],
    activity: ['查看执行回执', 'View operation receipt'],
  }
  return <section className="wb-error-recovery-card" data-testid="error-recovery-card">
    <div className="wb-error-recovery-head"><b>{recovery.title}</b></div>
    <p>{recovery.message}</p>
    <div>
      <button type="button" className="wb-primary" onClick={() => {
        onAction(recovery)
        if (recovery.action === 'reconnect') setReconnectRequested(true)
      }}>{l(...labels[recovery.action])}</button>
      {recovery.action !== 'activity' && <button type="button" className="wb-ghost" onClick={onActivity}>
        {l('查看诊断记录', 'View diagnostics')}
      </button>}
    </div>
    {reconnectRequested && recovery.action === 'reconnect' && <p role="status">{l('已请求重连当前标签页。', 'Reconnect requested for this tab.')}</p>}
  </section>
}
