import { useEffect, useRef, useState } from 'react'
import { useConsole } from '../../console/consoleStore'
import { PythonEditor, type PythonEditorHandle } from '../../console/PythonEditor'
import { Button } from '../../design-system/primitives'
import { useLocale } from '../../i18n'
import { engineListEntries, engineWriteFile, readEngineFile } from '../../api/wasmEngine'
import { WORKSPACE_ROOT } from '../../api/workspaceFiles'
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
  const zh = useLocale((s) => s.locale === 'zh')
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
      consumeScript()
      editorRef.current?.focus()
    }
  }, [incomingScript, setCode, consumeScript])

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
      setCode(text)
      setActiveScriptPath(path)
      setPopover(null)
      setStatusNotice(zh ? `已打开 ${path}` : `Opened ${path}`)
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
      setActiveScriptPath(target)
      setPopover(null)
      setStatusNotice(zh ? `已保存 ${target}` : `Saved ${target}`)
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
              {zh
                ? `Python · openvsp · 第 ${cursor.line} 行, 第 ${cursor.col} 列`
                : `Python · openvsp · Ln ${cursor.line}, Col ${cursor.col}`}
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
              title={zh ? '从 /work 打开 .py 脚本' : 'Open .py script from /work'}
            >
              {zh ? '打开 .py' : 'Open .py'}
            </Button>
            <Button
              variant="ghost"
              size="xs"
              data-testid="console-save-py-btn"
              onClick={toggleSavePopover}
              title={zh ? '保存脚本到 /work/*.py' : 'Save script to /work/*.py'}
            >
              {zh ? '保存 .py' : 'Save .py'}
            </Button>
            <Button
              variant="ghost"
              size="xs"
              data-testid="console-history-btn"
              onClick={() => setPopover((p) => (p === 'history' ? null : 'history'))}
              title={zh ? `最近 ${history.length} 条执行历史` : `Last ${history.length} executed snippets`}
            >
              {zh ? `历史 (${history.length})` : `History (${history.length})`}
            </Button>
            <Button
              variant="ghost"
              size="xs"
              data-testid="console-restart"
              onClick={restart}
              title={zh ? '重启 Pyodide 内核（随时可用）' : 'Restart Pyodide kernel (available anytime)'}
            >
              {zh ? '重启内核' : 'Restart'}
            </Button>
            {busy && (
              <Button
                variant="soft-danger"
                size="xs"
                data-testid="console-stop"
                disabled={stopping}
                onClick={() => void stop()}
                title={zh ? '中止当前脚本执行（SIGINT + 超时强杀兜底）' : 'Stop current script execution (SIGINT + worker reset fallback)'}
              >
                {stopping ? (zh ? '中止中…' : 'Stopping…') : zh ? '中止' : 'Stop'}
              </Button>
            )}
            <Button
              variant="primary"
              size="xs"
              data-testid="console-run"
              disabled={busy || !code.trim()}
              onClick={() => void run()}
            >
              {busy ? (zh ? '运行中…' : 'Running…') : zh ? '运行 (Ctrl+Enter)' : 'Run'}
            </Button>
          </div>
        </div>

        {popover === 'open' && (
          <div className="studio-console-popover" data-testid="console-open-popover">
            <div className="studio-console-popover-head">
              <span>{zh ? '工作区 Python 脚本 (/work/**/*.py)' : 'Workspace Python scripts (/work/**/*.py)'}</span>
              <button type="button" className="studio-console-popover-close" onClick={() => setPopover(null)}>✕</button>
            </div>
            {loadingFiles ? (
              <div className="studio-console-popover-empty">{zh ? '加载中…' : 'Loading…'}</div>
            ) : pyFiles.length === 0 ? (
              <div className="studio-console-popover-empty">{zh ? '暂无 /work/*.py 文件，可先点击“保存 .py”。' : 'No /work/*.py files yet. Use "Save .py" to create one.'}</div>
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
              <span>{zh ? '保存脚本到工作区 (/work)' : 'Save script to workspace (/work)'}</span>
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
                {zh ? '确认保存' : 'Save'}
              </Button>
            </div>
          </div>
        )}

        {popover === 'history' && (
          <div className="studio-console-popover" data-testid="console-history-popover">
            <div className="studio-console-popover-head">
              <span>{zh ? `执行历史 (${history.length}/50)` : `Execution history (${history.length}/50)`}</span>
              <button type="button" className="studio-console-popover-close" onClick={() => setPopover(null)}>✕</button>
            </div>
            {history.length === 0 ? (
              <div className="studio-console-popover-empty">{zh ? '尚无执行记录。' : 'No history entries yet.'}</div>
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
            locale={zh ? 'zh' : 'en'}
            onChange={setCode}
            onRun={() => void run()}
            onCursor={(line, col) => setCursor({ line, col })}
          />
        </div>
      </div>

      <div className="studio-console-out">
        <div className="studio-console-bar">
          <span>{zh ? `输出 (${entries.length})` : `Output (${entries.length})`}</span>
          <Button variant="ghost" size="xs" disabled={!entries.length} onClick={clear}>
            {zh ? '清空' : 'Clear'}
          </Button>
        </div>
        <div ref={logRef} className="studio-console-log" data-testid="console-output">
          {entries.length === 0 ? (
            <div className="deck-empty">
              {zh
                ? '在此直接运行 Pyodide + OpenVSP API 脚本（支持 vk./vsp. 补全与 /work/*.py 读写）。按 Ctrl+Enter 执行。'
                : 'Run Pyodide + OpenVSP API scripts directly against /work (with vk./vsp. autocomplete & /work/*.py open/save). Press Ctrl+Enter to execute.'}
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
