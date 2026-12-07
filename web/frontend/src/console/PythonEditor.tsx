import { useEffect, useImperativeHandle, useRef, type Ref } from 'react'
import { Compartment, EditorState } from '@codemirror/state'
import { EditorView, keymap, lineNumbers, highlightActiveLine, highlightActiveLineGutter, drawSelection, hoverTooltip } from '@codemirror/view'
import { defaultKeymap, history, historyKeymap, indentWithTab } from '@codemirror/commands'
import { bracketMatching, foldGutter, foldKeymap, indentOnInput, indentUnit, syntaxHighlighting, HighlightStyle } from '@codemirror/language'
import { python } from '@codemirror/lang-python'
import { search, searchKeymap, openSearchPanel, closeSearchPanel, searchPanelOpen } from '@codemirror/search'
import { autocompletion, closeBrackets, closeBracketsKeymap, completionKeymap, type Completion, type CompletionContext, type CompletionResult } from '@codemirror/autocomplete'
import { tags } from '@lezer/highlight'
import { VK_API, VSP_API, VSP_ENUMS } from './apiCatalog.generated'
import { useStore } from '../store'

export interface PythonEditorHandle { focus: () => void; search: () => void; goToLine: (line: number) => void }
interface Props {
  code: string
  locale: string
  onChange: (code: string) => void
  onRun: () => void
  onCursor: (line: number, column: number) => void
  ref?: Ref<PythonEditorHandle>
}

const VK_COMPLETIONS: readonly Completion[] = VK_API.map(([name, sig, doc]) => ({
  label: name,
  type: 'function',
  detail: sig,
  info: doc || undefined,
  boost: 10,
}))

const VSP_COMPLETIONS: readonly Completion[] = [
  ...VSP_API.map(([name, sig, doc]): Completion => ({
    label: name,
    type: 'function',
    detail: sig,
    info: doc || undefined,
  })),
  ...VSP_ENUMS.map(([name, value]): Completion => ({
    label: name,
    type: 'constant',
    detail: `= ${value}`,
  })),
]

const VK_LOOKUP = new Map(VK_API.map(([name, sig, doc]) => [name, { sig, doc }]))
const VSP_LOOKUP = new Map(VSP_API.map(([name, sig, doc]) => [name, { sig, doc }]))
const VSP_ENUM_LOOKUP = new Map(VSP_ENUMS.map(([name, value]) => [name, value]))

const ROOT_COMPLETIONS: readonly Completion[] = [
  { label: 'vk', type: 'namespace', detail: 'vspkit high-level helper', boost: 20 },
  { label: 'vsp', type: 'namespace', detail: 'openvsp native 3.55.0 API', boost: 20 },
  { label: 'vspkit', type: 'namespace', detail: 'vspkit high-level helper', boost: 10 },
  { label: 'openvsp', type: 'namespace', detail: 'openvsp native 3.55.0 API', boost: 10 },
  { label: 'numpy', type: 'namespace', detail: 'numerical arrays' },
  { label: 'math', type: 'namespace', detail: 'standard math library' },
  { label: 'json', type: 'namespace', detail: 'JSON serializer' },
  { label: 'scipy', type: 'namespace', detail: 'optional scientific stack (14 MB)' },
  { label: 'matplotlib', type: 'namespace', detail: 'optional plotting stack (10 MB)' },
  { label: 'pandas', type: 'namespace', detail: 'optional DataFrame stack (5 MB)' },
]

function pythonApiCompletions(context: CompletionContext): CompletionResult | null {
  // 1) Attribute completion after `vk.`, `vspkit.`, `vsp.`, or `openvsp.`
  const attr = context.matchBefore(/\b(vk|vspkit|vsp|openvsp)\.([A-Za-z0-9_]*)$/)
  if (attr) {
    const dot = attr.text.indexOf('.')
    const ns = attr.text.slice(0, dot)
    const from = attr.from + dot + 1
    const options = ns === 'vk' || ns === 'vspkit' ? VK_COMPLETIONS : VSP_COMPLETIONS
    return { from, options, validFor: /^[A-Za-z0-9_]*$/ }
  }

  // 2) Live geometry names inside string quotes, e.g. vk.find_parms('Wing...')
  const quoted = context.matchBefore(/(['"])([A-Za-z0-9_\-. ]*)$/)
  if (quoted && (context.explicit || quoted.text.length >= 2)) {
    const geoms = useStore.getState().tree?.geoms ?? []
    if (geoms.length > 0) {
      const seen = new Set<string>()
      const options: Completion[] = []
      for (const g of geoms) {
        if (g.name && !seen.has(g.name)) {
          seen.add(g.name)
          options.push({ label: g.name, type: 'text', detail: `${g.type} (${g.id})` })
        }
      }
      if (options.length > 0) {
        return { from: quoted.from + 1, options, validFor: /^[A-Za-z0-9_\-. ]*$/ }
      }
    }
  }

  // 3) Top-level namespace completions
  const word = context.matchBefore(/\b[A-Za-z_][A-Za-z0-9_]*$/)
  if (!word) return null
  if (!context.explicit && word.text.length < 2) return null
  return { from: word.from, options: ROOT_COMPLETIONS, validFor: /^[A-Za-z0-9_]*$/ }
}

const pythonApiHover = hoverTooltip((view, pos) => {
  const line = view.state.doc.lineAt(pos)
  const rel = pos - line.from
  const re = /\b(vk|vspkit|vsp|openvsp)\.([A-Za-z_][A-Za-z0-9_]*)/g
  let match: RegExpExecArray | null
  while ((match = re.exec(line.text)) !== null) {
    const start = match.index
    const end = start + match[0].length
    if (rel < start || rel > end) continue
    const ns = match[1]
    const sym = match[2]
    const entry = ns === 'vk' || ns === 'vspkit' ? VK_LOOKUP.get(sym) : VSP_LOOKUP.get(sym)
    const enumVal = ns === 'vsp' || ns === 'openvsp' ? VSP_ENUM_LOOKUP.get(sym) : undefined
    if (!entry && enumVal === undefined) return null
    return {
      pos: line.from + start,
      end: line.from + end,
      above: true,
      create() {
        const dom = document.createElement('div')
        dom.className = 'cm-api-hover'
        const sigEl = document.createElement('div')
        sigEl.className = 'cm-api-hover-sig'
        sigEl.textContent = entry ? `${ns}.${sym}${entry.sig}` : `${ns}.${sym} = ${enumVal}`
        dom.appendChild(sigEl)
        if (entry?.doc) {
          const docEl = document.createElement('div')
          docEl.className = 'cm-api-hover-doc'
          docEl.textContent = entry.doc
          dom.appendChild(docEl)
        }
        return { dom }
      },
    }
  }
  return null
})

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
      autocompletion({ override: [pythonApiCompletions], activateOnTyping: true, maxRenderedOptions: 40 }),
      pythonApiHover,
      search({ top: true }), syntaxHighlighting(colors),
      language.current.of(EditorState.phrases.of(locale === 'zh' ? phrases : {})),
      EditorView.contentAttributes.of({ 'aria-label': locale === 'zh' ? 'Python 代码编辑器' : 'Python code editor', 'data-testid': 'console-input', spellcheck: 'false' }),
      keymap.of([
        { key: 'Mod-Enter', run: () => { callbacks.current.onRun(); return true } },
        ...completionKeymap, ...closeBracketsKeymap, ...defaultKeymap, ...historyKeymap, ...searchKeymap, ...foldKeymap, indentWithTab,
      ]),
      EditorView.updateListener.of((update) => {
        if (update.docChanged) callbacks.current.onChange(update.state.doc.toString())
        if (update.selectionSet || update.docChanged) {
          const pos = update.state.selection.main.head
          const line = update.state.doc.lineAt(pos)
          callbacks.current.onCursor(line.number, pos - line.from + 1)
        }
      }),
      EditorView.theme({
        '&': { height: '100%', backgroundColor: 'var(--bg-1)', color: 'var(--fg-0)' },
        '.cm-scroller': { overflow: 'auto', fontFamily: 'var(--mono)', fontSize: 'var(--text-code)', lineHeight: '1.6' },
        '.cm-content': { padding: '12px 0', caretColor: 'var(--focus)' },
        '.cm-gutters': { backgroundColor: 'var(--bg-1)', color: 'var(--fg-3)', border: 'none' },
        '.cm-activeLineGutter': { backgroundColor: 'var(--bg-3)', color: 'var(--fg-0)' },
        '.cm-activeLine': { backgroundColor: 'var(--accent-soft)' },
        '.cm-selectionBackground, &.cm-focused .cm-selectionBackground': { backgroundColor: 'var(--accent-soft)' },
        '.cm-cursor': { borderLeftColor: 'var(--focus)' },
        '.cm-panels': { backgroundColor: 'var(--bg-3)', color: 'var(--fg-0)' },
        '.cm-searchMatch': { backgroundColor: 'var(--warning)' },
        '.cm-searchMatch-selected': { backgroundColor: 'var(--line-strong)' },
        '.cm-tooltip': { backgroundColor: 'var(--bg-elevated, #1d222c)', border: '1px solid var(--border-default, #333c4d)', color: 'var(--text-primary, #e6edf3)', borderRadius: '6px', boxShadow: '0 8px 24px rgba(0,0,0,0.45)', fontSize: '11px', zIndex: 90 },
        '.cm-tooltip-autocomplete > ul': { fontFamily: 'var(--font-mono, monospace)', maxHeight: '220px' },
        '.cm-tooltip-autocomplete > ul > li': { padding: '3px 8px' },
        '.cm-tooltip-autocomplete > ul > li[aria-selected]': { backgroundColor: 'var(--accent, #2f81f7)', color: '#fff' },
        '.cm-completionDetail': { color: 'var(--text-muted, #8b949e)', marginLeft: '8px', fontStyle: 'normal', fontSize: '10px' },
        '.cm-completionInfo': { backgroundColor: 'var(--bg-surface, #161b22)', borderLeft: '1px solid var(--border-subtle, #2a3240)', padding: '6px 8px', fontSize: '11px', maxWidth: '300px', whiteSpace: 'pre-wrap' },
        '.cm-api-hover': { padding: '6px 8px', maxWidth: '380px', fontFamily: 'var(--font-mono, monospace)' },
        '.cm-api-hover-sig': { fontWeight: 600, color: 'var(--accent, #58a6ff)', wordBreak: 'break-word' },
        '.cm-api-hover-doc': { marginTop: '4px', fontFamily: 'var(--font-sans, sans-serif)', color: 'var(--text-secondary, #c9d1d9)', lineHeight: '1.4' },
      }, { dark: true }),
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
