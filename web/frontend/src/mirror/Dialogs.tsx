import { useEffect, useRef, useState } from 'react'
import { engineListFiles, filterExts, resolveWorkspaceDialogPath, saveWorkspaceModel, uploadWorkspaceFiles, workspaceEngineFs } from '../api/wasmEngine'
import { displayLabel, displayMessage, t, useLocale } from '../i18n'
import { sendMirror, useMirror } from './store'
import type { MDialog } from './types'

/**
 * Prompts raised by the GUI (fl_choice / fl_alert / fl_message). File choosers are answered
 * with the browser's file pickers by the engine (wasmEngine.ts).
 */
export function DialogHost() {
  const dialog = useMirror((s) => s.dialogs[0])
  if (!dialog) return null
  if (dialog.kind === 'file') return <WorkspaceFileDialog key={dialog.seq} dialog={dialog} />
  const buttons = dialog.kind === 'choice' ? [dialog.b0, dialog.b1, dialog.b2] : [t('dialog.ok')]
  return (
    <div className="modal-backdrop">
      <div className="modal prompt" role="dialog">
        <div className="modal-head">{dialog.kind === 'alert' ? t('dialog.alert') : dialog.kind === 'message' ? t('dialog.message') : t('dialog.title')}</div>
        <div className="prompt-msg">{displayMessage(dialog.msg)}</div>
        <div className="modal-foot">
          <span style={{ flex: 1 }} />
          {buttons.map((b, i) =>
            b ? (
              <button key={i} autoFocus={i === buttons.length - 1} onClick={() => answer(dialog, { result: i })}>
                {displayLabel(b)}
              </button>
            ) : null,
          )}
        </div>
      </div>
    </div>
  )
}

function WorkspaceFileDialog({ dialog }: { dialog: MDialog }) {
  const zh = useLocale(s => s.locale) === 'zh'
  const l = (en: string, cn: string) => zh ? cn : en
  const writing = !!dialog.mode
  const extensions = filterExts(dialog.filter)
  const matches = (path: string) => !extensions.length || extensions.some(ext => path.toLowerCase().endsWith('.' + ext.toLowerCase()))
  const [files, setFiles] = useState<string[]>([])
  const [path, setPath] = useState(writing ? dialog.preset?.split(/[\\/]/).pop() || '' : '')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [overwrite, setOverwrite] = useState(false)
  const input = useRef<HTMLInputElement>(null)
  useEffect(() => {
    let live = true
    engineListFiles('/work').then(items => { if (live) setFiles(items.map(item => item.path).sort()) }, err => { if (live) setError(String(err)) })
    return () => { live = false }
  }, [])
  const submit = async () => {
    if (!path || busy) return
    setBusy(true)
    setError('')
    try {
      const name = writing && extensions.length === 1 && !matches(path) ? `${path}.${extensions[0]}` : path
      const full = !name.startsWith('/') && !name.includes('/') && dialog.dir ? `${dialog.dir}/${name}` : name
      const target = await resolveWorkspaceDialogPath(full, writing)
      if (writing && !overwrite && (await workspaceEngineFs()).analyzePath(target).exists) {
        setOverwrite(true)
        return
      }
      if (dialog.seq < 0) await saveWorkspaceModel(target)
      answer(dialog, { result: 1, path: target })
    } catch (err) { setError(err instanceof Error ? err.message : String(err)) }
    finally { setBusy(false) }
  }
  return <div className="modal-backdrop" onKeyDown={e => { if (e.key === 'Escape' && !busy) answer(dialog, {}) }}>
    <form className="modal prompt" role="dialog" aria-modal="true" aria-label={displayLabel(dialog.title)} onSubmit={e => { e.preventDefault(); void submit() }}>
      <div className="modal-head">{displayLabel(dialog.title)} · /work</div>
      <div className="prompt-msg">
        {writing ? <input autoFocus aria-label={l('Workspace filename', '工作区文件名')} value={path} disabled={busy} onChange={e => { setPath(e.target.value); setOverwrite(false) }} /> : <>
          <select autoFocus aria-label={l('Workspace file', '工作区文件')} value={path} disabled={busy} onChange={e => setPath(e.target.value)}>
            <option value="">{l('Select a workspace file', '选择工作区文件')}</option>
            {files.filter(matches).map(file => <option key={file} value={file}>{file.slice(6)}</option>)}
          </select>
          <input ref={input} type="file" hidden multiple onChange={async e => {
            const selected = Array.from(e.target.files ?? [])
            e.target.value = ''
            if (!selected.length) return
            setBusy(true)
            setError('')
            try {
              const paths = await uploadWorkspaceFiles(selected)
              setFiles(old => [...new Set([...old, ...paths])].sort())
              const eligible = paths.filter(matches)
              setPath(eligible.length === 1 ? eligible[0] : '')
              if (!eligible.length) setError(l('No uploaded file matches this dialog.', '上传的文件不符合此对话框的格式。'))
            } catch (err) { setError(err instanceof Error ? err.message : String(err)) }
            finally { setBusy(false) }
          }} />
        </>}
        {overwrite && <p role="status">{l('Replace the existing workspace file?', '覆盖工作区中的现有文件？')}</p>}
        {error && <p role="alert">{error}</p>}
      </div>
      <div className="modal-foot">
        {!writing && <button type="button" disabled={busy} onClick={() => input.current?.click()}>{l('Upload files…', '上传文件…')}</button>}
        <span style={{ flex: 1 }} />
        <button type="button" disabled={busy} onClick={() => answer(dialog, {})}>{l('Cancel', '取消')}</button>
        <button type="submit" disabled={!path || busy}>{writing ? overwrite ? l('Replace', '覆盖') : l('Save', '保存') : l('Open', '打开')}</button>
      </div>
    </form>
  </div>
}

function answer(d: MDialog, r: { result?: number; path?: string }) {
  useMirror.getState().dialogDone(d.seq)
  if (d.seq >= 0) sendMirror({ op: 'dialog', seq: d.seq, result: r.result ?? 0, path: r.path ?? '' })
}
