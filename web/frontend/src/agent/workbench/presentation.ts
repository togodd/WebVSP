export { THREAD_KEY } from '../connectionStorage'
import type { UiContext } from './browserContext'
import type { ReasoningEffort } from './reasoning'

export type TurnDelivery = {
  id: string
  threadId: string
  text: string
  attachmentIds: string[]
  failed: boolean
  uiContext?: UiContext
  effort: ReasoningEffort
}

/** The status shown under the composer, in the same words the thread uses. */
export function statusText(status?: string): [string, string] {
  switch (status) {
    case 'running':
    case 'active':
      return ['运行中', 'Running']
    case 'waiting_approval':
      return ['等待确认', 'Waiting for approval']
    case 'waiting_question':
      return ['等待回答', 'Waiting for answer']
    case 'waiting_browser':
      return ['等待浏览器', 'Waiting for browser']
    case 'paused':
      return ['已暂停', 'Paused']
    case 'stopped':
      return ['已停止', 'Stopped']
    case 'completed':
      return ['已完成', 'Completed']
    case 'blocked':
      return ['已阻塞', 'Blocked']
    case 'failed':
      return ['失败', 'Failed']
    default:
      return ['就绪', 'Ready']
  }
}

export function formatTokens(count: number): string {
  if (count >= 1_000_000) return `${(count / 1_000_000).toFixed(1)}M tokens`
  if (count >= 1_000) return `${(count / 1_000).toFixed(1)}k tokens`
  return `${count} tokens`
}

export const fmtArgs = (args: Record<string, unknown>) =>
  Object.entries(args)
    .filter(([key]) => !key.startsWith('__'))
    .map(
      ([key, value]) =>
        `${key}=${typeof value === 'string' ? value : JSON.stringify(value)}`,
    )
    .join(' · ')
