import type { A3Event } from './api3'
import type { ReplyPart, ToolRecord } from './transcript'

export type DisplayReplyPart =
  | { kind: 'event'; event: A3Event }
  | { kind: 'tool'; record: ToolRecord }
  | { kind: 'light'; records: ToolRecord[] }

export const LIGHT_TOOLS = new Set([
  'atmosphere', 'calculate', 'vsp_base', 'knowledge_skill', 'task_workbench', 'vsp_inspect',
])

const toolName = (part: ToolRecord) =>
  String(part.call?.payload.tool ?? part.result?.payload.tool ?? '')

export function isFoldable(part: ToolRecord) {
  return part.result?.payload.ok === true && LIGHT_TOOLS.has(toolName(part))
}

export function groupReplyParts(parts: ReplyPart[]): DisplayReplyPart[] {
  const groups: DisplayReplyPart[] = []
  let light: ToolRecord[] = []
  const flush = () => {
    if (light.length >= 2) groups.push({ kind: 'light', records: light })
    else for (const record of light) groups.push({ kind: 'tool', record })
    light = []
  }
  for (const part of parts) {
    if (part.kind === 'tool' && isFoldable(part)) {
      light.push(part)
      continue
    }
    flush()
    groups.push(part.kind === 'tool' ? { kind: 'tool', record: part } : part)
  }
  flush()
  return groups
}
