import { memo } from 'react'
import ReactMarkdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import { useConsole } from '../../domain/console/consoleStore'
import { useT } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'

export const MarkdownView = memo(function MarkdownView({ text }: { text: string }) {
  const t = useT()

  return (
    <div className="md-body">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ href, children }) => (
            <a href={href} target="_blank" rel="noopener noreferrer">
              {children}
            </a>
          ),
          code: ({ className, children, ...rest }) => {
            const lang = /language-([\w-]+)/.exec(className ?? '')?.[1]?.toLowerCase() ?? ''
            const raw = String(children ?? '').replace(/\n$/, '')
            const isBlock = Boolean(className) || raw.includes('\n')
            if (!isBlock) {
              return (
                <code className="md-inline-code" {...rest}>
                  {children}
                </code>
              )
            }
            const isPython = lang === 'python' || lang === 'py' || /\bimport\s+(?:openvsp|vspkit)\b/.test(raw)
            return (
              <div className="md-code-block">
                <div className="md-code-head">
                  <span>{lang || t('copilot.md.code')}</span>
                  {isPython && (
                    <button
                      type="button"
                      className="md-code-act"
                      onClick={() => {
                        useConsole.getState().requestScript(raw)
                        useLayoutStore.getState().setDeckOpen(true, 'python')
                      }}
                    >
                      {t('copilot.md.openInConsole')}
                    </button>
                  )}
                </div>
                <pre>
                  <code>{raw}</code>
                </pre>
              </div>
            )
          },
        }}
      >
        {text}
      </ReactMarkdown>
    </div>
  )
})
