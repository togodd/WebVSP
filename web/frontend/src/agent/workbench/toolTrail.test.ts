import { describe, expect, it } from 'vitest'
import type { A3Event } from './api3'
import { groupReplyParts, isFoldable, toolStage } from './toolTrail'
import { parseSolverProgress, solverProgressText } from './solverProgress'
import type { ToolRecord } from './transcript'

const tool = (seq: number, name: string, ok = true): ToolRecord => ({
  kind: 'tool',
  call: { seq: seq-1, type: 'tool_call', payload: { tool: name }, run_id: 'r', thread_id: 't', created_at: '' } as A3Event,
  result: { seq, type: 'tool_result', payload: { tool: name, ok }, run_id: 'r', thread_id: 't', created_at: '' } as A3Event,
})

describe('professional execution trail', () => {
  it('localizes all 15 public tools and folds real read and setup actions', () => {
    const names = ['vsp_inspect', 'vsp_base', 'vsp_design', 'vsp_compare', 'flight_mechanics', 'engineering_math',
      'workspace', 'knowledge', 'task_update', 'vsp_python', 'vsp_analyze', 'vsp_trim', 'vsp_study', 'vsp_render', 'ask_user']
    for (const name of names) {
      expect(toolStage(name, (_, en) => en)).not.toBe(name)
      expect(toolStage(name, cn => cn)).toMatch(/[\u3400-\u9FFF]/)
    }
    for (const name of ['skill.load', 'kb.search', 'tool_contract', 'model_inspect', 'geometry_inspect',
      'design_candidate_inspect', 'design_candidate_list', 'design_new_base', 'design_snapshot', 'artifact_get',
      'analysis_list', 'analysis_get_run', 'workspace_list', 'workspace_read', 'atmosphere', 'calculate',
      'task_context', 'task_update', 'vsp_inspect', 'vsp_base', 'knowledge', 'engineering_math']) {
      expect(isFoldable(tool(2, name))).toBe(true)
    }
    for (const name of ['knowledge_skill', 'task_workbench', 'workspace_save_candidate', 'vsp_analyze'])
      expect(isFoldable(tool(2, name))).toBe(false)
  })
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
    expect(solverProgressText(parsed, cn => cn)).toBe('工况 2/4 · α=2° · 尾涡迭代 12 · log10 残差 -2.4')
  })
})
