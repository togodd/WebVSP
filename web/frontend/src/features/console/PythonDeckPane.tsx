import { useEffect, useRef, useState } from 'react'
import { useConsole } from '../../console/consoleStore'
import { PythonEditor, type PythonEditorHandle } from '../../console/PythonEditor'
import { Button } from '../../design-system/primitives'
import { useLocale } from '../../i18n'
import './console.css'

export function PythonDeckPane() {
  const zh = useLocale((s) => s.locale === 'zh')
  const code = useConsole((s) => s.code)
  const setCode = useConsole((s) => s.setCode)
  const busy = useConsole((s) => s.busy)
  const entries = useConsole((s) => s.entries)
  const run = useConsole((s) => s.run)
  const clear = useConsole((s) => s.clear)
  const restart = useConsole((s) => s.restart)
  const incomingScript = useConsole((s) => s.incomingScript)
  const consumeScript = useConsole((s) => s.consumeScript)

  const editorRef = useRef<PythonEditorHandle>(null)
  const logRef = useRef<HTMLDivElement>(null)
  const [cursor, setCursor] = useState({ line: 1, col: 1 })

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

  return (
    <div className="studio-console python-console" data-testid="python-deck-pane">
      <div className="studio-console-editor">
        <div className="studio-console-bar">
          <span>
            {zh
              ? `Python · openvsp · 第 ${cursor.line} 行, 第 ${cursor.col} 列`
              : `Python · openvsp · Ln ${cursor.line}, Col ${cursor.col}`}
          </span>
          <div style={{ display: 'inline-flex', gap: 4 }}>
            <Button variant="ghost" size="xs" disabled={busy} onClick={restart}>
              {zh ? '重启内核' : 'Restart'}
            </Button>
            <Button variant="primary" size="xs" data-testid="console-run" disabled={busy || !code.trim()} onClick={() => void run()}>
              {busy ? (zh ? '运行中…' : 'Running…') : zh ? '运行 (Ctrl+Enter)' : 'Run'}
            </Button>
          </div>
        </div>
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
                ? '在此直接运行 Pyodide + OpenVSP API 脚本（共享 /work 文件系统）。按 Ctrl+Enter 执行。'
                : 'Run Pyodide + OpenVSP API scripts directly against /work. Press Ctrl+Enter to execute.'}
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
