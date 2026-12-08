/** Keep actionable early errors as well as complete trailing output lines. */
export class ProgramDiagnostics {
  private pending = ''
  private errors: string[] = []
  private tail: string[] = []

  push(text: string) {
    const lines = (this.pending + text).split(/\r?\n/)
    this.pending = (lines.pop() ?? '').slice(0, 4096)
    for (const line of lines) {
      const bounded = line.slice(0, 4096)
      if (/error|fatal|invalid|nan|unable|segmentation|exited|degenerate|cannot|failed|abort|singular|negative|empty|zero area|no surfaces/i.test(line)) {
        this.errors.push(bounded)
        if (this.errors.length > 8) this.errors.shift()
      }
      this.tail.push(bounded)
      while (this.tail.length > 1 && this.tail.join('\n').length > 4000) this.tail.shift()
    }
  }

  summary(setup: string, settings?: Record<string, unknown>) {
    // Put actionable solver error/tail lines FIRST so bounded error details
    // never bury the root cause beneath long Requested settings JSON.
    const diagLines = [...new Set([...this.errors, ...this.tail.slice(-6), this.pending].filter(Boolean))]
    const diag = diagLines.join(' | ').slice(0, 320)
    const flow = setup.split(/\r?\n/).filter(line => /^\s*(Sref|Bref|Cref|X_cg|Y_cg|Z_cg|Mach|AoA|Beta|Vinf|Rho|WakeIters)\s*=/i.test(line)).slice(0, 12)
    const context = settings ? `Requested settings: ${JSON.stringify(settings)}` : ''
    return [diag, flow.join(', '), context].filter(Boolean).join('\n').trim()
  }
}
