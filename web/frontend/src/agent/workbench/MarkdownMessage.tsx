import { memo } from 'react'
import { MarkdownViewer } from '../../components/MarkdownViewer'

export const MarkdownMessage = memo(function MarkdownMessage({ content }: { content: string }) {
  return <MarkdownViewer className="wb-markdown" content={content} controls={false} />
})
