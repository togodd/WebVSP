import { describe, expect, it } from 'vitest'
import type { A3Event } from './api3'
import { groupReplyParts } from './toolTrail'
import { parseSolverProgress, solverProgressText } from './solverProgress'
import type { ToolRecord } from './transcript'

const tool = (seq: number, name: string, ok = true): ToolRecord => ({
  kind: 'tool',
  call: { seq: seq-1, type: 'tool_call', payload: { tool: name }, run_id: 'r', thread_id: 't', created_at: '' } as A3Event,
  result: { seq, type: 'tool_result', payload: { tool: name, ok }, run_id: 'r', thread_id: 't', created_at: '' } as A3Event,
})

describe('professional execution trail', () => {
  it('folds only consecutive successful lightweight calls', () => {
    const event = { kind: 'event' as const, event: { seq: 3, type: 'assistant_message', payload: {}, run_id: 'r', thread_id: 't', created_at: '' } as A3Event }
    const grouped = groupReplyParts([tool(2, 'calculate'), tool(4, 'atmosphere'), event, tool(6, 'vsp_analyze'), tool(8, 'vsp_inspect')])
    expect(grouped.map(part => part.kind)).toEqual(['light', 'event', 'tool', 'tool'])
    expect(groupReplyParts([tool(2, 'calculate'), tool(4, 'atmosphere'), tool(6, 'vsp_inspect', false)])
      .map(part => part.kind)).toEqual(['light', 'tool'])
  })

  it('reports real VSPAERO values without inventing a percentage', () => {
    const parsed = parseSolverProgress('Starting Case 2/4\\nAlpha = 2.0\\nWake Iteration: 12\\nlog10( MaxResidual ): -2.4')
    expect(parsed).toEqual({ caseIndex: 2, caseCount: 4, alphaDeg: 2, wakeIteration: 12, residual: -2.4 })
    expect(solverProgressText(parsed)).toBe('case 2/4 · α=2° · wake 12 · log10 residual -2.4')
  })
})
