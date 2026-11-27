import { memo } from 'react'
import Markdown, { type Components } from 'react-markdown'
import remarkGfm from 'remark-gfm'

const components: Components = {
  a: ({ href, children }) => href
    ? <a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
    : <span>{children}</span>,
  // Model output must not trigger automatic requests to external image URLs.
  img: ({ alt }) => alt ? <span>{alt}</span> : null,
  pre: ({ children }) => <pre tabIndex={0}>{children}</pre>,
  table: ({ children }) => <div className="wb-md-table" tabIndex={0}><table>{children}</table></div>,
}

export const MarkdownMessage = memo(function MarkdownMessage({ content }: { content: string }) {
  return <div className="wb-markdown">
    <Markdown remarkPlugins={[remarkGfm]} components={components} skipHtml>{content}</Markdown>
  </div>
})
