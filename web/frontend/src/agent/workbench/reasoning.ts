export const THREAD_REASONING_EFFORTS = ['default', 'off', 'low', 'medium'] as const
export type ThreadReasoningEffort = (typeof THREAD_REASONING_EFFORTS)[number]

/** Backward-compatible alias for turn/test requests. */
export const REASONING_EFFORTS = THREAD_REASONING_EFFORTS
export type ReasoningEffort = ThreadReasoningEffort

export function parseThreadReasoningEffort(value: unknown): ThreadReasoningEffort {
  if (value === 'off' || value === 'none') return 'off'
  if (value === 'low' || value === 'minimal') return 'low'
  if (value === 'medium' || value === 'high' || value === 'xhigh') return 'medium'
  return 'default'
}

export const CONTEXT_WINDOW_PRESETS = [32_768, 65_536, 131_072, 262_144] as const

export function formatContextWindow(tokens: number | null | undefined): string {
  const value = typeof tokens === 'number' && Number.isFinite(tokens) && tokens > 0 ? Math.round(tokens) : 131_072
  if (value % 1024 === 0) {
    const k = value / 1024
    return k >= 1024 && k % 1024 === 0 ? `${k / 1024}M` : `${k}K`
  }
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)}M`
  return `${Math.round(value / 1000)}K`
}
