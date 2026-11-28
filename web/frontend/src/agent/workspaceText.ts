export interface TextWindow {
  text: string
  truncated: boolean
  next_line: number | null
  end_line: number
  line_count: number
}

/**
 * Bound a line window by characters without skipping the line where the cut lands.
 * Returning end+1 after a mid-line cut loses the rest of that line.
 */
export function textWindow(lines: string[], start: number, count: number, maxChars = 12_000): TextWindow {
  const end = Math.min(lines.length, start - 1 + count)
  const full = lines.slice(start - 1, end).join('\n')
  const text = full.slice(0, maxChars)
  const truncated = text.length < full.length
  const consumedLines = text.split('\n').length
  return {
    text,
    truncated,
    next_line: truncated ? start - 1 + consumedLines : end < lines.length ? end + 1 : null,
    end_line: end,
    line_count: lines.length,
  }
}
