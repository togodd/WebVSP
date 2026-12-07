/**
 * Reusable standalone SVG and RFC-4180 CSV download utilities for Engineering Deck charts & tables.
 */

function csvCell(v: unknown): string {
  if (v === null || v === undefined) return ''
  const s = String(v)
  if (/[",\r\n]/.test(s)) return `"${s.replace(/"/g, '""')}"`
  return s
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  document.body.appendChild(a)
  a.click()
  a.remove()
  window.setTimeout(() => URL.revokeObjectURL(url), 1000)
}

export function downloadCsv(headers: string[], rows: Array<Array<unknown>>, filename: string): void {
  const lines = [headers.map(csvCell).join(','), ...rows.map((r) => r.map(csvCell).join(','))]
  const blob = new Blob([`${lines.join('\r\n')}\r\n`], { type: 'text/csv;charset=utf-8' })
  triggerBlobDownload(blob, filename.endsWith('.csv') ? filename : `${filename}.csv`)
}

/**
 * Serialize a live DOM SVG element into a self-contained `.svg` file with resolved colors
 * so standalone viewers (Illustrator, Inkscape, browsers) render text & strokes cleanly.
 */
export function downloadSvgElement(svgEl: SVGSVGElement | null, filename: string): boolean {
  if (!svgEl) return false
  const clone = svgEl.cloneNode(true) as SVGSVGElement
  if (!clone.getAttribute('xmlns')) {
    clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg')
  }
  const cs = getComputedStyle(document.documentElement)
  const resolveVar = (val: string | null): string | null => {
    if (!val) return val
    return val.replace(/var\((--[a-zA-Z0-9_-]+)\)/g, (_, name: string) => cs.getPropertyValue(name).trim() || '#94a3b8')
  }
  const bg = cs.getPropertyValue('--bg-surface').trim() || '#14171c'
  const fg = cs.getPropertyValue('--text-primary').trim() || '#e5e7eb'
  clone.style.background = bg
  clone.style.color = fg
  const all = [clone, ...Array.from(clone.querySelectorAll('*'))]
  for (const el of all) {
    for (const attr of ['stroke', 'fill']) {
      const raw = el.getAttribute(attr)
      if (!raw) continue
      if (raw === 'currentColor') {
        el.setAttribute(attr, fg)
      } else if (raw.includes('var(')) {
        const resolved = resolveVar(raw)
        if (resolved) el.setAttribute(attr, resolved)
      }
    }
  }
  const xml = `<?xml version="1.0" encoding="UTF-8"?>\n${new XMLSerializer().serializeToString(clone)}`
  const blob = new Blob([xml], { type: 'image/svg+xml;charset=utf-8' })
  triggerBlobDownload(blob, filename.endsWith('.svg') ? filename : `${filename}.svg`)
  return true
}

export function downloadChartContainerSvg(container: HTMLElement | null, filename: string): boolean {
  if (!container) return false
  const svg = container.querySelector('svg')
  return downloadSvgElement(svg, filename)
}
