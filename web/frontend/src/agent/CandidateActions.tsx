import { useState } from 'react'
import { useLocale } from '../i18n'
import { applyCandidateToLive, CandidateConflict, captureLiveBase, saveDesignCopy, undoCandidateApply, useCandidateApply, type ApplyMode } from './candidateApply'
import { useCandidateView, type CandidateSnapshot } from './candidateView'
import { candidateSnapshots } from './snapshotStore'

export function CandidateActions({ projectId, candidateRef, snapshot, mode, label, style = 'delivery' }: {
  projectId?: string
  candidateRef?: string
  snapshot?: CandidateSnapshot | null
  mode?: ApplyMode
  label: string
  style?: 'delivery' | 'banner'
}) {
  const zh = useLocale(state => state.locale) === 'zh'
  const l = (cn: string, en: string) => zh ? cn : en
  const [busy, setBusy] = useState(false)
  const [notice, setNotice] = useState('')
  const [failure, setFailure] = useState(false)
  const [savedCopy, setSavedCopy] = useState<string>()
  const [conflict, setConflict] = useState<'patch' | 'undo'>()
  const current = useCandidateView(state => state.snapshot)
  const applied = useCandidateApply(state => state.undo)
  const currentRef = candidateRef ?? snapshot?.candidate_ref
  const rebased = current?.rebased && current.candidate_ref === currentRef && currentRef ? current : undefined
  const useSnapshot = rebased ?? snapshot
  const applyMode = useSnapshot?.applyMode ?? mode ?? 'full_model'
  const undo = applied && (currentRef ? applied.candidateRef === currentRef : applied.digest === snapshot?.snapshot_sha256)
  const canApply = Boolean(projectId && currentRef || useSnapshot?.applyMode)
  const cls = style === 'banner' ? 'candidate-banner-action' : 'wb-dc-btn'

  async function load() {
    if (useSnapshot) return useSnapshot
    if (!projectId || !currentRef) throw new Error('Select a project candidate.')
    const { loadCandidate } = await import('./workbench/candidatePreview')
    return (await loadCandidate(projectId, currentRef)).snapshot
  }

  async function perform(work: () => Promise<string | undefined>) {
    if (busy) return
    setBusy(true); setNotice(''); setFailure(false)
    try {
      const message = await work()
      if (message) { setNotice(message); setConflict(undefined) }
    } catch (error) {
      setFailure(true)
      if (error instanceof CandidateConflict) setConflict(error.code)
      setNotice(error instanceof Error ? error.message : String(error))
    } finally { setBusy(false) }
  }

  const apply = () => perform(async () => {
    const design = await load()
    if (design.applyMode === 'patch_edit') {
      await applyCandidateToLive(design)
    } else {
      const base = await captureLiveBase()
      if (!window.confirm(l('整机替换实时模型？当前模型的手改不会合并，应用前快照可撤回。',
                            'Replace the entire live model? Current manual edits will be displaced. The previous snapshot can be restored.'))) return
      await applyCandidateToLive(design, base)
    }
    return l('已应用到实时模型。', 'Applied to the live model.')
  })
  const rebase = () => perform(async () => {
    if (!projectId || !currentRef) return
    const { rebaseCandidate } = await import('./workbench/candidatePreview')
    await rebaseCandidate(projectId, currentRef)
    return l('重演预览已就绪。检查叠加差异后再应用。', 'Rebased preview is ready. Review the overlay before applying.')
  })
  const save = () => perform(async () => {
    const design = await load()
    const path = await saveDesignCopy(candidateSnapshots.get(design.snapshot_sha256), label)
    setSavedCopy(path)
    return l(`副本已保存到 ${path}`, `Copy saved to ${path}`)
  })
  const openCopy = () => perform(async () => {
    if (!savedCopy || !window.confirm(l(`打开 ${savedCopy}？当前模型未保存的改动会丢失。`,
      `Open ${savedCopy}? Unsaved changes to the current model will be lost.`))) return
    const { openWorkspaceModel } = await import('../api/openWorkspaceModel')
    await openWorkspaceModel(savedCopy)
    useCandidateView.getState().clear()
    useCandidateApply.getState().clearUndo()
    return l(`已打开 ${savedCopy}`, `Opened ${savedCopy}`)
  })
  const undoAction = () => perform(async () => {
    await undoCandidateApply()
    return l('已恢复应用前模型。', 'Restored the pre-apply model.')
  })
  const saveManual = () => perform(async () => {
    const base = await captureLiveBase()
    const path = await saveDesignCopy(base.bytes, `${base.name.split('/').at(-1) ?? 'model'}-manual-edits`)
    setConflict('undo')
    setNotice(l(`当前手改已保存到 ${path}`, `Manual edits saved to ${path}`))
  })
  const force = () => perform(async () => {
    const base = await captureLiveBase()
    if (!window.confirm(l('强制恢复应用前快照？当前实时模型中的后续手改会被替换。',
                          'Force restore the pre-apply snapshot? Subsequent manual edits in the live model will be replaced.'))) return
    await undoCandidateApply(base)
    return l('已显式恢复应用前快照。', 'Restored the pre-apply snapshot.')
  })

  return <>
    {canApply && !undo && <button type="button" className={cls} data-testid={style === 'banner' ? 'candidate-apply' : 'delivery-apply'}
      disabled={busy} onClick={() => void apply()}>
      {applyMode === 'patch_edit'
        ? (rebased ? l('应用重演预览', 'Apply rebased preview') : l('应用到当前模型', 'Apply to live model'))
        : l('整机替换…', 'Replace live model…')}
    </button>}
    {(canApply || snapshot) && <button type="button" className={cls} data-testid="candidate-save-copy"
      disabled={busy} onClick={() => void save()}>{l('另存为副本', 'Save a copy')}</button>}
    {savedCopy && <button type="button" className={cls} disabled={busy} onClick={() => void openCopy()}>
      {l('打开已保存的副本…', 'Open saved copy…')}
    </button>}
    {undo && <button type="button" className={cls} data-testid={style === 'banner' ? 'candidate-undo' : 'delivery-undo'}
      disabled={busy} onClick={() => void undoAction()}>{l('撤回本次应用', 'Undo apply')}</button>}
    {conflict === 'patch' && projectId && currentRef && <button type="button" className={cls}
      data-testid="candidate-rebase" disabled={busy} onClick={() => void rebase()}>
      {l('基于最新模型重演并预览', 'Rebase and preview')}
    </button>}
    {conflict === 'undo' && undo && <>
      <button type="button" className={cls} data-testid="candidate-save-manual" disabled={busy}
        onClick={() => void saveManual()}>{l('保存当前手改副本', 'Save current manual edits')}</button>
      <button type="button" className={cls} data-testid="candidate-force-undo" disabled={busy}
        onClick={() => void force()}>{l('强制恢复…', 'Force restore…')}</button>
    </>}
    {!!notice && <span role={failure ? 'alert' : 'status'} data-testid="candidate-action-status"
      className={failure ? 'candidate-banner-error' : 'candidate-banner-note'}>{notice}</span>}
  </>
}
