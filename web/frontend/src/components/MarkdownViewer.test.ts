import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it } from 'vitest'
import { MarkdownViewer } from './MarkdownViewer'

const render = (content: string, options: { controls?: boolean; plainText?: boolean } = {}) =>
  renderToStaticMarkup(createElement(MarkdownViewer, { content, ...options }))

describe('shared Markdown viewer', () => {
  it('renders semantic Markdown and GFM with keyboard-reachable table and code regions', () => {
    const html = render('# Report\n\n- Check `Sref`\n\n| Mach |\n| --- |\n| 0.2 |\n\n```text\nSI\n```')
    expect(html).toContain('<h1>Report</h1>')
    expect(html).toContain('<ul>')
    expect(html).toContain('<code>Sref</code>')
    expect(html).toContain('class="cad-md-table" tabindex="0"><table>')
    expect(html).toContain('<pre tabindex="0"><code')
    expect(html).toMatch(/Copy code|复制代码/)
  })

  it('drops raw HTML, blocks unsafe link protocols and renders images as text', () => {
    const html = render('![Wing view](https://example.test/pixel)\n\n<script>bad()</script>\n\n' +
      '[safe](https://example.test/manual) [unsafe](javascript:alert%281%29)')
    expect(html).not.toMatch(/<script|bad\(\)|<img|example\.test\/pixel|javascript:/)
    expect(html).toContain('Wing view')
    expect(html).toContain('target="_blank" rel="noopener noreferrer"')
    expect(html).toContain('<span>unsafe</span>')
  })

  it('preserves plain text without parsing it and supports inline rendering without a toolbar', () => {
    const plain = render('# Literal', { plainText: true })
    expect(plain).toContain('# Literal')
    expect(plain).not.toContain('<h1>')
    expect(render('# Chat', { controls: false })).not.toContain('cad-md-toolbar')
  })
})
