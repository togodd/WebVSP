import { isValidElement, useEffect, useId, useRef, useState, type ReactNode } from 'react'
import Markdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { useLocale } from '../i18n'
import { CadIcon } from './CadIcon'
import './MarkdownViewer.css'

const plugins = [remarkGfm]

function useCopyLabels() {
  const zh = useLocale(state => state.locale) === 'zh'
  return (cn: string, en: string) => zh ? cn : en
}

function CopyButton({ text, code = false }: { text: string; code?: boolean }) {
  const l = useCopyLabels()
  const [result, setResult] = useState<{ text: string; ok: boolean }>()
  const label = code ? l('复制代码', 'Copy code') : l('复制', 'Copy')
  return <button type="button" className="cad-md-button" onClick={async () => {
    try {
      await navigator.clipboard.writeText(text)
      setResult({ text, ok: true })
    } catch {
      setResult({ text, ok: false })
    }
  }}><span aria-live="polite">{result?.text === text
    ? result.ok ? l('已复制', 'Copied') : l('复制失败', 'Copy failed')
    : label}</span></button>
}

function CodeBlock({ children }: { children?: ReactNode }) {
  const text = isValidElement<{ children?: ReactNode }>(children) ? children.props.children : undefined
  return <div className="cad-md-code">
    {typeof text === 'string' && <CopyButton text={text} code />}
    <pre tabIndex={0}>{children}</pre>
  </div>
}

const components: Components = {
  a: ({ href, children }) => href
    ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
    : <span>{children}</span>,
  img: ({ alt }) => alt ? <span>{alt}</span> : null,
  pre: ({ children }) => <CodeBlock>{children}</CodeBlock>,
  table: ({ children }) => <div className="cad-md-table" tabIndex={0}><table>{children}</table></div>,
}

export function MarkdownViewer({ content, controls = true, plainText = false, className }: {
  content: string
  controls?: boolean
  plainText?: boolean
  className?: string
}) {
  const l = useCopyLabels()
  const [mode, setMode] = useState<'rendered' | 'source'>('rendered')
  return <div className={`cad-markdown${className ? ` ${className}` : ''}`} data-testid="markdown-viewer">
    {controls && <div className="cad-md-toolbar">
      <div className="cad-md-segment" role="group" aria-label={l('阅读模式', 'Reading mode')}>
        <button type="button" className="cad-md-button" aria-pressed={mode === 'rendered'}
          onClick={() => setMode('rendered')}>{l('渲染', 'Rendered')}</button>
        <button type="button" className="cad-md-button" aria-pressed={mode === 'source'}
          onClick={() => setMode('source')}>{l('原文', 'Source')}</button>
      </div>
      <CopyButton text={content} />
    </div>}
    {mode === 'source' || plainText
      ? <pre className="cad-md-source" data-testid="markdown-source" tabIndex={0}>{content}</pre>
      : <div className="cad-markdown-content" data-testid="markdown-rendered">
        <Markdown remarkPlugins={plugins} components={components} skipHtml>{content}</Markdown>
      </div>}
  </div>
}

export function MarkdownPreviewModal({ title, subtitle, references, content, plainText, onClose }: {
  title: string
  subtitle?: ReactNode
  references?: ReactNode
  content: string
  plainText?: boolean
  onClose: () => void
}) {
  const l = useCopyLabels()
  const id = useId()
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const element = dialog.current
    element?.showModal()
    return () => { element?.close() }
  }, [])
  return <dialog ref={dialog} className="cad-md-modal" aria-labelledby={id}
    onCancel={event => { event.preventDefault(); onClose() }}
    onClick={event => { if (event.target === event.currentTarget) onClose() }}>
    <article>
      <header className="cad-md-modal-head">
        <div><h2 id={id}>{title}</h2>{subtitle && <div className="cad-md-subtitle">{subtitle}</div>}</div>
        <button type="button" className="cad-md-button" title={l('关闭', 'Close')} aria-label={l('关闭', 'Close')} onClick={onClose}>
          <CadIcon name="close" />
        </button>
      </header>
      {references && <nav className="cad-md-references" aria-label={l('参考文档', 'References')}>{references}</nav>}
      <div className="cad-md-modal-body"><MarkdownViewer content={content} plainText={plainText} /></div>
    </article>
  </dialog>
}
