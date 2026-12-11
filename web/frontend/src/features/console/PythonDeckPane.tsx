import { useEffect, useRef, useState } from 'react'
import { useConsole } from '../../domain/console/consoleStore'
import { PythonEditor, type PythonEditorHandle } from './PythonEditor'
import { Button } from '../../design-system/primitives'
import { useLocale, useT } from '../../i18n'
import { engineListEntries, engineStatFile, engineWriteFile, readEngineFile } from '../../api/wasmEngine'
import { WORKSPACE_ROOT } from '../../api/workspacePath'
import { useWorkspaceFiles } from '../../workspace/store'
import './console.css'

type ActivePopover = null | 'open' | 'save' | 'history'

function normalizeScriptPath(raw: string): string {
  let clean = raw.trim().replace(/\\/g, '/')
  if (!clean) clean = 'script.py'
  if (!clean.endsWith('.py')) clean += '.py'
  if (!clean.startsWith('/')) clean = `${WORKSPACE_ROOT}/${clean.replace(/^\/+/, '')}`
  return clean
}

export function PythonDeckPane() {
  const locale = useLocale((s) => s.locale)
  const t = useT()
  const code = useConsole((s) => s.code)
  const setCode = useConsole((s) => s.setCode)
  const busy = useConsole((s) => s.busy)
  const stopping = useConsole((s) => s.stopping)
  const entries = useConsole((s) => s.entries)
  const history = useConsole((s) => s.history)
  const activeScriptPath = useConsole((s) => s.activeScriptPath)
  const setActiveScriptPath = useConsole((s) => s.setActiveScriptPath)
  const run = useConsole((s) => s.run)
  const stop = useConsole((s) => s.stop)
  const clear = useConsole((s) => s.clear)
  const restart = useConsole((s) => s.restart)
  const incomingScript = useConsole((s) => s.incomingScript)
  const consumeScript = useConsole((s) => s.consumeScript)

  const editorRef = useRef<PythonEditorHandle>(null)
  const logRef = useRef<HTMLDivElement>(null)
  const lastDiskCodeRef = useRef<string | null>(null)
  const lastDiskMtimeRef = useRef<number | null>(null)
  const workspaceFiles = useWorkspaceFiles((s) => s.files)
  const [cursor, setCursor] = useState({ line: 1, col: 1 })
  const [popover, setPopover] = useState<ActivePopover>(null)
  const [pyFiles, setPyFiles] = useState<string[]>([])
  const [loadingFiles, setLoadingFiles] = useState(false)
  const [savePathInput, setSavePathInput] = useState('')
  const [statusNotice, setStatusNotice] = useState<string | null>(null)
  const [statusErr, setStatusErr] = useState<string | null>(null)

  useEffect(() => {
    if (incomingScript !== null) {
      setCode(incomingScript)
      lastDiskCodeRef.current = incomingScript
      consumeScript()
      editorRef.current?.focus()
    }
  }, [incomingScript, setCode, consumeScript])

  useEffect(() => {
    lastDiskMtimeRef.current = null
  }, [activeScriptPath])

  // Auto-reload currently open `/work/.../*.py` file when Agent updates it on disk
  // (works for nested subdirectories too by statting `activeScriptPath` directly;
  // skips overwrite when the user has unsaved local edits).
  useEffect(() => {
    if (!activeScriptPath) return
    let cancelled = false
    void engineStatFile(activeScriptPath)
      .then(async (st) => {
        if (cancelled || !st) return
        if (lastDiskMtimeRef.current !== null && st.mtime === lastDiskMtimeRef.current) return
        lastDiskMtimeRef.current = st.mtime
        const bytes = await readEngineFile(activeScriptPath)
        if (cancelled) return
        const diskText = new TextDecoder('utf-8', { fatal: false }).decode(bytes)
        const curCode = useConsole.getState().code
        const isClean = lastDiskCodeRef.current === null || curCode === lastDiskCodeRef.current
        if (isClean && diskText !== curCode) {
          lastDiskCodeRef.current = diskText
          setCode(diskText)
          setStatusNotice(t('console.openedFile', { path: activeScriptPath }))
        }
      })
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [activeScriptPath, workspaceFiles, setCode, t])

  useEffect(() => {
    if (logRef.current) logRef.current.scrollTop = logRef.current.scrollHeight
  }, [entries.length])

  useEffect(() => {
    if (!statusNotice && !statusErr) return
    const timer = setTimeout(() => {
      setStatusNotice(null)
      setStatusErr(null)
    }, 3500)
    return () => clearTimeout(timer)
  }, [statusNotice, statusErr])

  async function toggleOpenPopover() {
    if (popover === 'open') {
      setPopover(null)
      return
    }
    setPopover('open')
    setLoadingFiles(true)
    setStatusErr(null)
    try {
      const all = await engineListEntries(WORKSPACE_ROOT)
      const scripts = all
        .filter((e) => !e.isDir && e.name.toLowerCase().endsWith('.py'))
        .map((e) => e.path)
        .sort((a, b) => a.localeCompare(b))
      setPyFiles(scripts)
    } catch (error) {
      setPyFiles([])
      setStatusErr(error instanceof Error ? error.message : String(error))
    } finally {
      setLoadingFiles(false)
    }
  }

  function toggleSavePopover() {
    if (popover === 'save') {
      setPopover(null)
      return
    }
    setSavePathInput(activeScriptPath ?? `${WORKSPACE_ROOT}/script.py`)
    setPopover('save')
  }

  async function openScriptFile(path: string) {
    setStatusErr(null)
    try {
      const bytes = await readEngineFile(path)
      const text = new TextDecoder('utf-8', { fatal: false }).decode(bytes)
      lastDiskCodeRef.current = text
      const entry = useWorkspaceFiles.getState().files.find((f) => f.path === path)
      lastDiskMtimeRef.current = entry?.mtime ?? null
      setCode(text)
      setActiveScriptPath(path)
      setPopover(null)
      setStatusNotice(t('console.openedFile', { path }))
      editorRef.current?.focus()
    } catch (error) {
      setStatusErr(error instanceof Error ? error.message : String(error))
    }
  }

  async function saveScriptFile() {
    setStatusErr(null)
    const target = normalizeScriptPath(savePathInput)
    try {
      await engineWriteFile(target, new TextEncoder().encode(code))
      lastDiskCodeRef.current = code
      setActiveScriptPath(target)
      setPopover(null)
      setStatusNotice(t('console.savedFile', { path: target }))
      void useWorkspaceFiles.getState().refresh(true)
    } catch (error) {
      setStatusErr(error instanceof Error ? error.message : String(error))
    }
  }

  return (
    <div className="studio-console python-console" data-testid="python-deck-pane">
      <div className="studio-console-editor">
        <div className="studio-console-bar">
          <div className="studio-console-meta">
            <span>
              {t('console.cursorMeta', { line: cursor.line, col: cursor.col })}
            </span>
            {activeScriptPath && (
              <span className="studio-console-file-pill" title={activeScriptPath}>
                {activeScriptPath.replace(/^\/work\//, '')}
              </span>
            )}
            {statusNotice && <span className="studio-console-notice">{statusNotice}</span>}
            {statusErr && <span className="studio-console-err-pill">{statusErr}</span>}
          </div>
          <div className="studio-console-actions">
            <Button
              variant="ghost"
              size="xs"
              data-testid="console-open-py-btn"
              onClick={() => void toggleOpenPopover()}
              title={t('console.openPyTitle')}
            >
              {t('console.openPy')}
            </Button>
            <Button
              variant="ghost"
              size="xs"
              data-testid="console-save-py-btn"
              onClick={toggleSavePopover}
              title={t('console.savePyTitle')}
            >
              {t('console.savePy')}
            </Button>
            <Button
              variant="ghost"
              size="xs"
              data-testid="console-history-btn"
              onClick={() => setPopover((p) => (p === 'history' ? null : 'history'))}
              title={t('console.historyTitle', { count: history.length })}
            >
              {t('console.historyBtn', { count: history.length })}
            </Button>
            <Button
              variant="ghost"
              size="xs"
              data-testid="console-restart"
              onClick={restart}
              title={t('console.restartTitle')}
            >
              {t('console.restart')}
            </Button>
            {busy && (
              <Button
                variant="soft-danger"
                size="xs"
                data-testid="console-stop"
                disabled={stopping}
                onClick={() => void stop()}
                title={t('console.stopTitle')}
              >
                {stopping ? t('console.stopping') : t('console.stop')}
              </Button>
            )}
            <Button
              variant="primary"
              size="xs"
              data-testid="console-run"
              disabled={busy || !code.trim()}
              onClick={() => void run()}
            >
              {busy ? t('console.running') : t('console.run')}
            </Button>
          </div>
        </div>

        {popover === 'open' && (
          <div className="studio-console-popover" data-testid="console-open-popover">
            <div className="studio-console-popover-head">
              <span>{t('console.openPopoverTitle')}</span>
              <button type="button" className="studio-console-popover-close" onClick={() => setPopover(null)}>✕</button>
            </div>
            {loadingFiles ? (
              <div className="studio-console-popover-empty">{t('console.loading')}</div>
            ) : pyFiles.length === 0 ? (
              <div className="studio-console-popover-empty">{t('console.openPopoverEmpty')}</div>
            ) : (
              <div className="studio-console-popover-list">
                {pyFiles.map((path) => (
                  <button
                    key={path}
                    type="button"
                    className="studio-console-popover-item"
                    data-testid="console-open-py-item"
                    onClick={() => void openScriptFile(path)}
                  >
                    <span>{path}</span>
                  </button>
                ))}
              </div>
            )}
          </div>
        )}

        {popover === 'save' && (
          <div className="studio-console-popover" data-testid="console-save-popover">
            <div className="studio-console-popover-head">
              <span>{t('console.savePopoverTitle')}</span>
              <button type="button" className="studio-console-popover-close" onClick={() => setPopover(null)}>✕</button>
            </div>
            <div className="studio-console-save-row">
              <input
                type="text"
                className="studio-console-save-input"
                data-testid="console-save-path-input"
                value={savePathInput}
                onChange={(e) => setSavePathInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void saveScriptFile()
                  if (e.key === 'Escape') setPopover(null)
                }}
                placeholder="/work/script.py"
              />
              <Button variant="primary" size="xs" data-testid="console-save-confirm-btn" onClick={() => void saveScriptFile()}>
                {t('console.saveConfirm')}
              </Button>
            </div>
          </div>
        )}

        {popover === 'history' && (
          <div className="studio-console-popover" data-testid="console-history-popover">
            <div className="studio-console-popover-head">
              <span>{t('console.historyPopoverTitle', { count: history.length })}</span>
              <button type="button" className="studio-console-popover-close" onClick={() => setPopover(null)}>✕</button>
            </div>
            {history.length === 0 ? (
              <div className="studio-console-popover-empty">{t('console.historyEmpty')}</div>
            ) : (
              <div className="studio-console-popover-list">
                {history.map((snippet, idx) => {
                  const firstLine = snippet.split(/\r?\n/).find((l) => l.trim()) ?? snippet
                  return (
                    <button
                      key={`${idx}-${firstLine.slice(0, 24)}`}
                      type="button"
                      className="studio-console-popover-item"
                      data-testid="console-history-item"
                      onClick={() => {
                        setCode(snippet)
                        setPopover(null)
                        editorRef.current?.focus()
                      }}
                      title={snippet}
                    >
                      <span className="studio-console-history-idx">#{idx + 1}</span>
                      <span className="studio-console-history-preview">{firstLine.slice(0, 96)}</span>
                    </button>
                  )
                })}
              </div>
            )}
          </div>
        )}

        <div className="studio-console-cm">
          <PythonEditor
            ref={editorRef}
            code={code}
            locale={locale}
            onChange={setCode}
            onRun={() => void run()}
            onCursor={(line, col) => setCursor({ line, col })}
          />
        </div>
      </div>

      <div className="studio-console-out">
        <div className="studio-console-bar">
          <span>{t('console.outputCount', { count: entries.length })}</span>
          <Button variant="ghost" size="xs" disabled={!entries.length} onClick={clear}>
            {t('console.clear')}
          </Button>
        </div>
        <div ref={logRef} className="studio-console-log" data-testid="console-output">
          {entries.length === 0 ? (
            <div className="deck-empty">
              {t('console.outputEmpty')}
            </div>
          ) : (
            entries.map((entry) => (
              <div key={entry.id} className={`console-entry${entry.ok ? '' : ' is-err'}`}>
                <div className="console-entry-meta">
                  <span>{entry.ok ? '✓' : '✕'}</span>
                  <span>{entry.ms} ms</span>
                </div>
                {entry.stdout && <pre className="console-entry-pre">{entry.stdout}</pre>}
                {entry.value && <pre className="console-entry-pre">{entry.value}</pre>}
                {entry.error && <pre className="console-entry-err">{entry.error}</pre>}
              </div>
            ))
          )}
        </div>
      </div>
    </div>
  )
}
