import { useState } from 'react'
import type { Recovery } from './recovery'

export function ErrorRecoveryCard({ recovery, l, onSuggestion, onActivity }: {
  recovery: Recovery
  l: (cn: string, en: string) => string
  onSuggestion: (text: string) => void
  onActivity: () => void
}) {
  const [shown, setShown] = useState(false)
  return <section className="wb-error-recovery-card" data-testid="error-recovery-card">
    <div className="wb-error-recovery-head"><b>{recovery.title}</b><span>{recovery.action === 'vlm' ? 'VLM' : l('可恢复', 'Recoverable')}</span></div>
    <p>{recovery.message}</p>
    {shown && <pre>{recovery.suggestion}</pre>}
    <div>
      <button type="button" className="wb-primary" onClick={() => onSuggestion(recovery.suggestion)}>
        {recovery.action === 'vlm' ? l('切换 VLM 模式重算', 'Retry with VLM') : l('预填重试建议', 'Prepare retry')}
      </button>
      <button type="button" className="wb-ghost" onClick={() => { setShown(!shown); if (shown) onActivity() }}>
        {shown ? l('查看原始诊断日志', 'View raw diagnostics') : l('查看建议', 'Show suggestion')}
      </button>
    </div>
  </section>
}
