import { describe, expect, it } from 'vitest'
import { textWindow } from './workspaceText'

describe('textWindow', () => {
  it('returns the requested lines when the character budget is not reached', () => {
    const lines = Array.from({ length: 300 }, (_, i) => `line-${i}`)
    const window = textWindow(lines, 1, 200)
    expect(window.truncated).toBe(false)
    expect(window.next_line).toBe(201)
    expect(window.line_count).toBe(300)
  })

  it('points at the line where a mid-line cut occurred instead of skipping it', () => {
    const lines = Array.from({ length: 300 }, (_, i) => `${i}:` + 'x'.repeat(100))
    const window = textWindow(lines, 1, 200)
    expect(window.truncated).toBe(true)
    expect(window.next_line).toBe(window.text.split('\n').length)
    expect(window.next_line).toBeLessThan(201)
    expect(window.text.endsWith('x')).toBe(true)
  })
})
