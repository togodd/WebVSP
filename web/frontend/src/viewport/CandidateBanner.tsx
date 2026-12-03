import { useState } from 'react'
import { useCandidateView } from '../agent/candidateView'
import { applyCandidateToLive, undoCandidateApply, useCandidateApply } from '../agent/candidateApply'
import { useLocale } from '../i18n'
import { useStore } from '../store'

/** The Agent's candidate: open it as the tab's own model, or save it as a file. */
export function CandidateBanner() {
  const label = useCandidateView((state) => state.label)
  const digest = useCandidateView(state => state.digest)
  const revision = useCandidateView((state) => state.revision)
  const opened = useCandidateView((state) => state.opened)
  const openedPath = useCandidateView((state) => state.openedPath)
  const clear = useCandidateView((state) => state.clear)
  const mode = useCandidateView(state => state.mode)
  const setMode = useCandidateView(state => state.setMode)
  const [busy, setBusy] = useState<'open' | 'save' | 'apply' | 'undo' | null>(null)
  const [note, setNote] = useState('')
  const [failure, setFailure] = useState('')
  const undo = useCandidateApply(state => state.undo?.digest === digest)
  const zh = useLocale((state) => state.locale) === 'zh'
  const l = (cn: string, en: string) => (zh ? cn : en)
  if (!label) return null

  const open = async () => {
    if (!window.confirm(l('把候选作为工作区里的新文件打开？当前模型未保存的改动会丢失。',
                          'Open this candidate as a new workspace file? Unsaved changes will be lost.'))) return
    setBusy('open'); setFailure(''); setNote('')
    try {
      const { openCandidateAsModel } = await import('../agent/designBridge')
      const result = await openCandidateAsModel()
      if (!result.ok) setFailure(result.message ?? l('打开失败', 'Could not open the candidate'))
      else setNote(l(`已打开 ${result.path}；可直接编辑，Ctrl+S 或下方按钮保存。`,
                     `Opened ${result.path}; edit it and save with Ctrl+S or the button below.`))
    } finally { setBusy(null) }
  }

  const save = async () => {
    setBusy('save'); setFailure(''); setNote('')
    try {
      const { saveCandidateModel } = await import('../agent/designBridge')
      const result = await saveCandidateModel(openedPath ?? '')
      if (result.ok) setNote(l(`已保存到 ${result.path}`, `Saved to ${result.path}`))
      else setFailure(result.message ?? l('保存失败', 'Save failed'))
    } finally { setBusy(null) }
  }

  const apply = async () => {
    if (!window.confirm(l('把候选应用到当前实时模型？当前模型会保留为可撤回快照。',
                          'Apply this candidate to the live model? The current model will be kept as an undo snapshot.'))) return
    setBusy('apply'); setFailure(''); setNote('')
    try {
      const result = await applyCandidateToLive()
      if (!result.ok) setFailure(result.message ?? l('应用失败', 'Apply failed'))
      else setNote(l('已应用到实时模型，可在下方撤回。', 'Applied to the live model; undo is available below.'))
    } finally { setBusy(null) }
  }

  const undoApply = async () => {
    if (!window.confirm(l('撤回会恢复到应用前的模型；应用后手动做的修改将丢失。继续？',
                          'Undo restores the pre-apply model; manual edits made after applying will be lost. Continue?'))) return
    setBusy('undo'); setFailure(''); setNote('')
    try {
      const result = await undoCandidateApply()
      if (!result.ok) setFailure(result.message ?? l('撤回失败', 'Undo failed'))
      else setNote(l('已撤回本次应用。', 'Restored the pre-apply model.'))
    } finally { setBusy(null) }
  }

  return <div className={`candidate-banner${undo ? ' is-applied' : opened ? ' is-opened' : ''}`}
    role="status" data-testid="candidate-banner" data-state={undo ? 'applied' : opened ? 'opened' : 'preview'}>
    <span className={`candidate-banner-dot${opened || undo ? ' is-open' : ''}`} aria-hidden="true" />
    <span className="candidate-banner-text">
      {undo ? l('已应用到实时模型（可撤回）', 'Applied to the live model (undo available)')
        : opened ? l('已打开为可编辑模型', 'Open as an editable model') : l('候选预览（未应用）', 'Candidate preview (not applied)')}
      {' · '}{label}
      {revision > 1 && !opened && <span className="candidate-banner-rev"> · {l(`第 ${revision} 次更新`, `update ${revision}`)}</span>}
      {(note || failure) && <span className={failure ? 'candidate-banner-error' : 'candidate-banner-note'}>
        {' · '}{failure || note}
      </span>}
    </span>
    {!opened && <div className="candidate-mode" role="group" aria-label={l('模型对比模式', 'Model comparison mode')}>
      {(['current', 'candidate', 'overlay'] as const).map(value => <button key={value} type="button"
        className="candidate-banner-action" aria-pressed={mode === value} onClick={() => { setMode(value); useStore.getState().refitAll() }}>
        {value === 'current' ? l('当前', 'Current') : value === 'candidate' ? l('候选', 'Candidate') : l('叠加', 'Overlay')}
      </button>)}
    </div>}
    {!opened && <button type="button" className="candidate-banner-action" data-testid="candidate-apply"
      disabled={busy !== null} onClick={() => void apply()}>
      {busy === 'apply' ? l('应用中…', 'Applying…') : l('应用到当前模型', 'Apply to live model')}
    </button>}
    {undo && <button type="button" className="candidate-banner-action is-undo" data-testid="candidate-undo"
      disabled={busy !== null} onClick={() => void undoApply()}>
      {busy === 'undo' ? l('撤回中…', 'Undoing…') : l('撤回本次应用', 'Undo apply')}
    </button>}
    {!opened && <button type="button" className="candidate-banner-action" data-testid="candidate-open"
      disabled={busy !== null} onClick={() => void open()}>
      {busy === 'open' ? l('打开中…', 'Opening…') : l('在 WebVSP 中打开', 'Open in WebVSP')}
    </button>}
    {opened && <button type="button" className="candidate-banner-action" data-testid="candidate-save"
      disabled={busy !== null} onClick={() => void save()}>
      {busy === 'save' ? l('保存中…', 'Saving…') : l('保存到工作区', 'Save to workspace')}
    </button>}
    <button type="button" className="candidate-banner-close" onClick={clear} aria-label={l('关闭候选预览', 'Dismiss candidate preview')}>×</button>
  </div>
}
