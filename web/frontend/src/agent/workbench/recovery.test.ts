import { describe, expect, it } from 'vitest'
import type { A3Event } from './api3'
import { recoveryFromParts } from './recovery'
import type { ReplyPart } from './transcript'

const result = (data: Record<string, unknown>, ok = true): ReplyPart => ({
  kind: 'tool',
  call: { seq: 1, type: 'tool_call', payload: { tool: 'vsp_analyze' }, run_id: 'r', thread_id: 't', created_at: '' } as A3Event,
  result: { seq: 2, type: 'tool_result', payload: { tool: 'vsp_analyze', ok, data }, run_id: 'r', thread_id: 't', created_at: '' } as A3Event,
})

describe('workbench recovery state', () => {
  it('turns a native convergence hint into a VLM recovery prompt', () => {
    expect(recoveryFromParts([result({ digest: { convergence_hint: {
      status: 'unconverged', actions: ['Increase wake iterations'],
    } } })])).toMatchObject({ action: 'vlm', message: 'Increase wake iterations' })
  })

  it('keeps a failed tool visible as a retryable state', () => {
    expect(recoveryFromParts([result({}, false)])).toMatchObject({ action: 'retry', title: 'Tool recovery required' })
  })
})
