import { record } from './analysisViews'
import type { ReplyPart } from './transcript'

export type Recovery = {
  title: string
  message: string
  suggestion: string
  action: 'vlm' | 'retry'
}

function convergenceHint(data: Record<string, unknown>) {
  const direct = record(data.convergence_hint)
  if (Object.keys(direct).length) return direct
  const digest = record(data.digest)
  if (Object.keys(record(digest.convergence_hint)).length) return record(digest.convergence_hint)
  for (const item of Array.isArray(data.batch) ? data.batch : []) {
    const row = record(item), hint = record(record(row.digest).convergence_hint)
    if (Object.keys(hint).length) return hint
  }
  return {}
}

export function recoveryFromParts(parts: ReplyPart[]): Recovery | undefined {
  for (const part of [...parts].reverse()) {
    if (part.kind === 'tool' && part.result) {
      const payload = part.result.payload
      const hint = convergenceHint(record(payload.data))
      if (Object.keys(hint).length) {
        const actions = Array.isArray(hint.actions) ? hint.actions.filter((item): item is string => typeof item === 'string') : []
        return {
          title: hint.status === 'invalid_nonphysical' ? 'Native evidence rejected' : 'Native solve did not converge',
          message: actions[0] ?? 'Inspect the native solver setup before using this result.',
          suggestion: 'Use VLM for the same frozen snapshot (GeomSet=-1, ThinGeomSet=0), increase wake iterations, and rerun the comparison.',
          action: 'vlm',
        }
      }
      if (payload.ok === false) return {
        title: 'Tool recovery required',
        message: typeof payload.error === 'string' ? payload.error : 'The native tool returned no usable result.',
        suggestion: 'Inspect the failure, correct the native arguments, and rerun the same frozen snapshot.',
        action: 'retry',
      }
    }
    if (part.kind === 'event' && part.event.type === 'error') return {
      title: 'Run interrupted',
      message: String(part.event.payload.message ?? 'The Agent run failed.'),
      suggestion: 'Retry from the last verified candidate and keep the original requirements unchanged.',
      action: 'retry',
    }
  }
  return undefined
}
