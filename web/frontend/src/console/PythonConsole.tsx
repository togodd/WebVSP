import { useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from 'react'
import { useLocale } from '../i18n'
import { useConsole } from './consoleStore'
import { PythonEditor, type PythonEditorHandle } from './PythonEditor'
import './pythonConsole.css'

type Bounds = { x: number; y: number; w: number; h: number }
const WINDOW_KEY = 'webvsp.python.window'
function initialBounds(): Bounds {
  try {
    const b = JSON.parse(localStorage.getItem(WINDOW_KEY) ?? 'null')
    if (b && ['x', 'y', 'w', 'h'].every(k => Number.isFinite(b[k]))) return b
  } catch { /* unavailable storage */ }
  return { x: 60, y: 70, w: 960, h: 680 }
}
function viewportBounds() {
  const top = Math.max(0, Math.min(window.innerHeight - 40, document.querySelector('.topbar')?.getBoundingClientRect().bottom ?? 8))
  const bottom = Math.min(window.innerHeight - 8, document.querySelector('.app-statusbar, .status-bar, .statusbar')?.getBoundingClientRect().top ?? window.innerHeight - 32)
  return { x: 8, y: top + 8, w: Math.max(1, window.innerWidth - 16), h: Math.max(1, bottom - top - 16) }
}
function clamp(b: Bounds, available: Bounds): Bounds {
  const w = Math.min(available.w, Math.max(440, b.w))
  const h = Math.min(available.h, Math.max(340, b.h))
  return { w, h, x: Math.max(available.x, Math.min(b.x, available.x + available.w - w)), y: Math.max(available.y, Math.min(b.y, available.y + available.h - h)) }
}

/** Nonmodal editor over the live model. Draft and Python session survive closing this window. */
export function PythonConsole({ docked = false, active = true }: { docked?: boolean; active?: boolean }) {
  const { open: floatingOpen, busy, entries, history, code, incomingScript, consumeScript, setCode, run, clear, restart, close } = useConsole()
  const open = docked ? active : floatingOpen
  const locale = useLocale(s => s.locale)
  const l = (zh: string, en: string) => locale === 'zh' ? zh : en
  const seconds = (ms: number) => (ms / 1000).toLocaleString(locale === 'zh' ? 'zh-CN' : 'en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
  const [bounds, setBounds] = useState(initialBounds)
  const [available, setAvailable] = useState(viewportBounds)
  const [maximized, setMaximized] = useState(false)
  const [split, setSplit] = useState(72)
  const [cursor, setCursor] = useState({ line: 1, column: 1 })
  const [menu, setMenu] = useState<'history' | 'more' | null>(null)
  const [confirm, setConfirm] = useState<{ kind: 'restart' } | { kind: 'history'; code: string; line?: number } | null>(null)
  const pendingLine = useRef<number | null>(null)
  const editor = useRef<PythonEditorHandle>(null)
  const output = useRef<HTMLDivElement>(null)
  const panes = useRef<HTMLDivElement>(null)
  const windowRef = useRef<HTMLDivElement>(null)
  const cancelButton = useRef<HTMLButtonElement>(null)
  const gesture = useRef<{ type: 'move' | 'resize' | 'split'; x: number; y: number; bounds: Bounds } | null>(null)
  const shown = maximized ? available : clamp(bounds, available)

  useEffect(() => {
    if (docked) return
    const update = () => setAvailable(viewportBounds())
    window.addEventListener('resize', update)
    update()
    return () => window.removeEventListener('resize', update)
  }, [docked, open])
  useEffect(() => { if (!docked) try { localStorage.setItem(WINDOW_KEY, JSON.stringify(bounds)) } catch { /* unavailable storage */ } }, [bounds, docked])
  useEffect(() => { if (output.current && (!docked || open)) output.current.scrollTop = output.current.scrollHeight }, [entries.length, busy, docked])
  useEffect(() => { if (docked && !active) setMenu(null) }, [docked, active])
  useEffect(() => { if (confirm) cancelButton.current?.focus() }, [confirm])
  useEffect(() => {
    if (!open || !menu) return
    const outside = (e: PointerEvent) => { if (!(e.target as Element).closest('.python-menu-anchor')) setMenu(null) }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open, menu])
  const begin = (type: 'move' | 'resize' | 'split', e: ReactPointerEvent<HTMLElement>) => {
    if (e.button !== 0 || (type === 'move' && ((e.target as Element).closest('button') || maximized))) return
    e.preventDefault()
    e.currentTarget.setPointerCapture(e.pointerId)
    gesture.current = { type, x: e.clientX, y: e.clientY, bounds: shown }
  }
  const move = (e: ReactPointerEvent<HTMLElement>) => {
    const g = gesture.current
    if (!g) return
    if (g.type === 'split') {
      const area = panes.current?.getBoundingClientRect()
      if (area) setSplit(Math.max(30, Math.min(85, (e.clientY - area.top) / area.height * 100)))
    } else {
      setBounds(clamp(g.type === 'move'
        ? { ...g.bounds, x: g.bounds.x + e.clientX - g.x, y: g.bounds.y + e.clientY - g.y }
        : { ...g.bounds, w: g.bounds.w + e.clientX - g.x, h: g.bounds.h + e.clientY - g.y }, available))
    }
  }
  useEffect(() => {
    if (pendingLine.current !== null && open) {
      editor.current?.goToLine(pendingLine.current)
      pendingLine.current = null
    }
  }, [code, open])
  function loadScript(script: string, line?: number) {
    setMenu(null)
    if (code && script !== code) setConfirm({ kind: 'history', code: script, line })
    else { pendingLine.current = line ?? null; setCode(script); if (script === code && line) editor.current?.goToLine(line); else editor.current?.focus() }
  }
  useEffect(() => {
    if (docked && open && !busy && !confirm && incomingScript !== null) {
      consumeScript()
      loadScript(incomingScript)
    }
  }, [docked, open, busy, confirm, incomingScript, consumeScript, code, setCode])
  const last = entries.at(-1)
  if (!docked && !open) return null
  return (
    <div ref={windowRef} className={`python-console${docked ? ' python-console-docked' : ''}`} style={docked ? undefined : { left: shown.x, top: shown.y, width: shown.w, height: shown.h }} role={docked ? 'region' : 'dialog'} aria-modal={docked ? undefined : false} aria-label={l('Python 脚本编辑器', 'Python Script Editor')} data-testid="console-window"
      onKeyDown={e => {
        e.stopPropagation()
        if (e.key === 'Escape') { setMenu(null); if (confirm) { setConfirm(null); editor.current?.focus() } }
      }} onKeyUp={e => e.stopPropagation()}>
      {!docked && <header className="python-title" onPointerDown={e => begin('move', e)} onPointerMove={move} onPointerUp={() => { gesture.current = null }} onPointerCancel={() => { gesture.current = null }} onDoubleClick={e => { if (!(e.target as Element).closest('button')) setMaximized(v => !v) }}>
        <span className="python-title-name"><span className="python-file-icon">Py</span>{l('Python 脚本编辑器', 'Python Script Editor')}</span>
        <div className="python-window-actions">
          <button title={l(maximized ? '还原窗口' : '最大化', maximized ? 'Restore' : 'Maximize')} aria-label={l(maximized ? '还原窗口' : '最大化', maximized ? 'Restore' : 'Maximize')} onClick={() => setMaximized(v => !v)}>{maximized ? '❐' : '□'}</button>
          <button title={l('关闭', 'Close')} aria-label={l('关闭', 'Close')} onClick={() => { setMenu(null); setConfirm(null); close() }}>×</button>
        </div>
      </header>}
      <div className="python-toolbar">
        <span className="python-draft" title={l('草稿自动保存在此浏览器，不是工作区文件', 'Draft saved in this browser, not a workspace file')}>script.py <span>· {l('本地草稿', 'Local draft')}</span></span>
        <button className="python-run" data-testid="console-run" disabled={busy || !code.trim()} onClick={() => void run()} title={l('运行完整脚本（Ctrl/⌘+Enter）', 'Run entire script (Ctrl/⌘+Enter)')}>▶ {busy ? l('运行中…', 'Running…') : l('运行', 'Run')}</button>
        <div className="python-menu-anchor">
          <button aria-expanded={menu === 'history'} aria-haspopup="menu" onClick={() => setMenu(menu === 'history' ? null : 'history')}>{l('历史', 'History')} ▾</button>
          {menu === 'history' && <div className="python-dropdown python-history" role="menu" aria-label={l('运行历史', 'Run history')}>
            {!history.length && <p>{l('尚无运行历史', 'No run history yet')}</p>}
            {history.map((script, i) => <button role="menuitem" key={i} title={script} onClick={() => loadScript(script)}><span>#{history.length - i}</span> {script.split('\n').find(line => line.trim())}</button>)}
          </div>}
        </div>
        <div className="python-menu-anchor">
          <button aria-label={l('编辑器操作', 'Editor actions')} aria-expanded={menu === 'more'} aria-haspopup="menu" onClick={() => setMenu(menu === 'more' ? null : 'more')}>⋯</button>
          {menu === 'more' && <div className="python-dropdown" role="menu">
            <button role="menuitem" onClick={() => { setMenu(null); editor.current?.search() }}>{l('查找 / 替换', 'Find / Replace')} <kbd>⌘/Ctrl F</kbd></button>
            <button role="menuitem" disabled={busy} onClick={() => { setMenu(null); setConfirm({ kind: 'restart' }) }}>{l('重启 Python 会话', 'Restart Python session')}</button>
          </div>}
        </div>
      </div>
      <div className="python-panes" ref={panes}>
        <div className="python-edit-pane" style={{ flexBasis: `${split}%` }}>
          <PythonEditor ref={editor} code={code} locale={locale} onChange={setCode} onRun={() => void run()} onCursor={(line, column) => setCursor({ line, column })} />
          <div className="python-editor-status"><span>{l(`第 ${cursor.line} 行，第 ${cursor.column} 列`, `Ln ${cursor.line}, Col ${cursor.column}`)}</span><span>{l('空格：4', 'Spaces: 4')} · Python · UTF-8</span></div>
        </div>
        <div className="python-splitter" role="separator" tabIndex={0} aria-label={l('调整输出高度', 'Resize output')} aria-orientation="horizontal" aria-valuemin={30} aria-valuemax={85} aria-valuenow={Math.round(split)}
          onPointerDown={e => begin('split', e)} onPointerMove={move} onPointerUp={() => { gesture.current = null }} onPointerCancel={() => { gesture.current = null }} onKeyDown={e => { if (e.key === 'ArrowUp' || e.key === 'ArrowDown') { e.preventDefault(); setSplit(v => Math.max(30, Math.min(85, v + (e.key === 'ArrowUp' ? -5 : 5)))) } }} />
        <section className="python-output-pane" aria-label={l('输出', 'Output')}>
          <div className="python-output-heading"><span>{l('输出', 'Output')}</span><button onClick={clear} disabled={!entries.length}>{l('清空输出', 'Clear output')}</button></div>
          <div ref={output} className="python-output" data-testid="console-output" role="log" aria-live="polite">
            {!entries.length && !busy && <p className="python-empty">{l('就绪。运行脚本后在此查看输出。', 'Ready. Run a script to see its output here.')}</p>}
            {entries.map(e => {
              const line = e.error?.match(/File ["'](?:<exec>|<console>|<string>)["'], line (\d+)/g)?.at(-1)?.match(/line (\d+)/)?.[1]
              return <article className="python-output-entry" key={e.id}>
                <div className={'python-result ' + (e.ok ? 'success' : 'error')}>{e.ok ? l('运行成功', 'Completed') : l('运行失败', 'Failed')} · {seconds(e.ms)} s
                  {line && <button onClick={() => { if (code === e.code) editor.current?.goToLine(Number(line)); else loadScript(e.code, Number(line)) }}>{l(`第 ${line} 行`, `Line ${line}`)}</button>}
                </div>
                {e.stdout && <pre>{e.stdout}</pre>}
                {e.value && <pre className="python-value">{e.value}</pre>}
                {e.error && <pre className="python-error">{e.error}</pre>}
              </article>
            })}
            {busy && <p className="python-empty">{l('正在运行完整脚本…', 'Running entire script…')}</p>}
          </div>
        </section>
      </div>
      <footer className="python-bottom"><span className={last && !last.ok ? 'python-error' : ''}>● {busy ? l('运行中', 'Running') : last ? (last.ok ? l('运行成功', 'Completed') : l('运行失败', 'Failed')) : l('Python 就绪', 'Python ready')}</span><span>Ctrl/⌘+Enter · {l('运行完整脚本', 'Run entire script')}</span></footer>
      {!docked && !maximized && <div className="python-resize" aria-hidden="true" onPointerDown={e => begin('resize', e)} onPointerMove={move} onPointerUp={() => { gesture.current = null }} onPointerCancel={() => { gesture.current = null }} />}
      {confirm && <div className="python-confirm-shade"><section className="python-confirm" role="alertdialog" aria-modal="true" aria-labelledby="python-confirm-title" aria-describedby="python-confirm-copy" onKeyDown={e => {
        if (e.key !== 'Tab') return
        const buttons = e.currentTarget.querySelectorAll<HTMLButtonElement>('button')
        if (e.shiftKey && document.activeElement === buttons[0]) { e.preventDefault(); buttons[buttons.length - 1].focus() }
        else if (!e.shiftKey && document.activeElement === buttons[buttons.length - 1]) { e.preventDefault(); buttons[0].focus() }
      }}>
        <h3 id="python-confirm-title">{confirm.kind === 'restart' ? l('重启 Python 会话？', 'Restart Python session?') : l('替换当前草稿？', 'Replace current draft?')}</h3>
        <p id="python-confirm-copy">{confirm.kind === 'restart' ? l('将清除 Python 变量与导入状态。编辑草稿、运行记录和当前 OpenVSP 模型保留。', 'Python variables and imports will reset. The draft, run records and current OpenVSP model are kept.') : l('载入脚本会替换当前编辑内容。', 'Loading this script will replace the current editor content.')}</p>
        <div><button ref={cancelButton} onClick={() => { setConfirm(null); editor.current?.focus() }}>{l('取消', 'Cancel')}</button><button className="python-run" disabled={confirm.kind === 'restart' && busy} onClick={() => { if (confirm.kind === 'restart') restart(); else { pendingLine.current = confirm.line ?? null; setCode(confirm.code) } setConfirm(null); editor.current?.focus() }}>{confirm.kind === 'restart' ? l('重启', 'Restart') : l('替换草稿', 'Replace draft')}</button></div>
      </section></div>}
    </div>
  )
}
