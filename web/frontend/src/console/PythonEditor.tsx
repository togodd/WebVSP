import { useEffect, useImperativeHandle, useRef, type Ref } from 'react'
import { Compartment, EditorState } from '@codemirror/state'
import { EditorView, keymap, lineNumbers, highlightActiveLine, highlightActiveLineGutter, drawSelection } from '@codemirror/view'
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands'
import { bracketMatching, foldGutter, foldKeymap, indentOnInput, indentUnit, syntaxHighlighting, HighlightStyle } from '@codemirror/language'
import { python } from '@codemirror/lang-python'
import { search, searchKeymap, openSearchPanel, closeSearchPanel, searchPanelOpen } from '@codemirror/search'
import { closeBrackets, closeBracketsKeymap } from '@codemirror/autocomplete'
import { tags } from '@lezer/highlight'

export interface PythonEditorHandle { focus: () => void; search: () => void; goToLine: (line: number) => void }
interface Props {
  code: string
  locale: string
  onChange: (code: string) => void
  onRun: () => void
  onCursor: (line: number, column: number) => void
  ref?: Ref<PythonEditorHandle>
}
const colors = HighlightStyle.define([
  { tag: [tags.keyword, tags.modifier], color: '#c792ea' },
  { tag: [tags.string, tags.special(tags.string)], color: '#c3d88d' },
  { tag: [tags.number, tags.bool, tags.null], color: '#f2b67b' },
  { tag: tags.comment, color: '#7f8da5', fontStyle: 'italic' },
  { tag: [tags.function(tags.variableName), tags.definition(tags.variableName)], color: '#82aaff' },
  { tag: [tags.typeName, tags.className], color: '#ffcb6b' },
  { tag: tags.operator, color: '#89ddff' },
])
const phrases: Record<string, string> = {
  'Find': '查找', 'Replace': '替换', 'next': '下一处', 'previous': '上一处', 'all': '全部',
  'match case': '区分大小写', 'by word': '全词匹配', 'regexp': '正则表达式',
  'replace': '替换', 'replace all': '全部替换', 'close': '关闭', 'No matches': '没有匹配项',
  'Fold line': '折叠行', 'Unfold line': '展开行', 'to': '至',
  'Go to line': '跳转到行', 'go': '跳转', 'current match': '当前匹配项', 'on line': '所在行',
  'replaced match on line $': '已替换第 $ 行匹配项', 'replaced $ matches': '已替换 $ 个匹配项',
}

export function PythonEditor({ code, locale, onChange, onRun, onCursor, ref }: Props) {
  const host = useRef<HTMLDivElement>(null)
  const view = useRef<EditorView | null>(null)
  const callbacks = useRef({ onChange, onRun, onCursor })
  callbacks.current = { onChange, onRun, onCursor }
  const language = useRef(new Compartment())
  useImperativeHandle(ref, () => ({
    focus: () => view.current?.focus(),
    search: () => { if (view.current) openSearchPanel(view.current) },
    goToLine: (number) => {
      const v = view.current
      if (!v) return
      const line = v.state.doc.line(Math.max(1, Math.min(number, v.state.doc.lines)))
      v.dispatch({ selection: { anchor: line.from }, effects: EditorView.scrollIntoView(line.from, { y: 'center' }) })
      v.focus()
    },
  }), [])
  useEffect(() => {
    const v = new EditorView({ parent: host.current!, state: EditorState.create({ doc: code, extensions: [
      lineNumbers(), highlightActiveLineGutter(), highlightActiveLine(), drawSelection(), history(),
      python(), bracketMatching(), closeBrackets(), indentOnInput(), indentUnit.of('    '), foldGutter(),
      search({ top: true }), syntaxHighlighting(colors),
      language.current.of(EditorState.phrases.of(locale === 'zh' ? phrases : {})),
      EditorView.contentAttributes.of({ 'aria-label': locale === 'zh' ? 'Python 代码编辑器' : 'Python code editor', 'data-testid': 'console-input', spellcheck: 'false' }),
      keymap.of([{ key: 'Mod-Enter', run: () => { callbacks.current.onRun(); return true } }, ...closeBracketsKeymap, ...defaultKeymap, ...historyKeymap, ...searchKeymap, ...foldKeymap, indentWithTab]),
      EditorView.updateListener.of((update) => {
        if (update.docChanged) callbacks.current.onChange(update.state.doc.toString())
        if (update.selectionSet || update.docChanged) {
          const pos = update.state.selection.main.head
          const line = update.state.doc.lineAt(pos)
          callbacks.current.onCursor(line.number, pos - line.from + 1)
        }
      }),
      EditorView.theme({ '&': { height: '100%', backgroundColor: 'var(--bg-1)', color: 'var(--fg-0)' }, '.cm-scroller': { overflow: 'auto', fontFamily: 'var(--mono)', fontSize: 'var(--text-code)', lineHeight: '1.6' }, '.cm-content': { padding: '12px 0', caretColor: 'var(--focus)' }, '.cm-gutters': { backgroundColor: 'var(--bg-1)', color: 'var(--fg-3)', border: 'none' }, '.cm-activeLineGutter': { backgroundColor: 'var(--bg-3)', color: 'var(--fg-0)' }, '.cm-activeLine': { backgroundColor: 'var(--accent-soft)' }, '.cm-selectionBackground, &.cm-focused .cm-selectionBackground': { backgroundColor: 'var(--accent-soft)' }, '.cm-cursor': { borderLeftColor: 'var(--focus)' }, '.cm-panels': { backgroundColor: 'var(--bg-3)', color: 'var(--fg-0)' }, '.cm-searchMatch': { backgroundColor: 'var(--warning)' }, '.cm-searchMatch-selected': { backgroundColor: 'var(--line-strong)' } }, { dark: true }),
    ] }) })
    view.current = v
    v.focus()
    return () => { v.destroy(); view.current = null }
    // Create once: external edits and language changes are dispatched without resetting undo/selection.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])
  useEffect(() => {
    const v = view.current
    if (v && v.state.doc.toString() !== code) v.dispatch({ changes: { from: 0, to: v.state.doc.length, insert: code } })
  }, [code])
  useEffect(() => {
    const v = view.current
    if (!v) return
    const searchOpen = searchPanelOpen(v.state)
    const searchFocus = !!v.dom.querySelector('.cm-search')?.contains(document.activeElement)
    if (searchOpen) closeSearchPanel(v)
    v.dispatch({ effects: language.current.reconfigure(EditorState.phrases.of(locale === 'zh' ? phrases : {})) })
    v.contentDOM.setAttribute('aria-label', locale === 'zh' ? 'Python 代码编辑器' : 'Python code editor')
    if (searchOpen) {
      openSearchPanel(v)
      if (!searchFocus) v.dom.querySelector<HTMLInputElement>('.cm-search input')?.blur()
    }
  }, [locale])
  return <div className="python-editor" ref={host} />
}
