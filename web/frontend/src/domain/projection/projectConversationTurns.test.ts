import { describe, expect, it } from 'vitest'
import { describeTool, projectConversationTurns } from './projectConversationTurns'

describe('describeTool', () => {
  it('does not expose an internal candidate reference for live canvas approvals', () => {
    const candidateRef = 'da2aa58a03eb46adb2c3e56f78914fec'

    const english = describeTool('fs_write', 'en', { action: 'apply_live', candidate_ref: candidateRef })
    const chinese = describeTool('fs_write', 'zh', { action: 'apply_live', candidate_ref: candidateRef })

    expect(english.title).toBe('Apply to Viewport')
    expect(chinese.title).toBe('应用到视口')
    expect(english.title).not.toContain(candidateRef)
    expect(chinese.title).not.toContain(candidateRef)
  })

  it('keeps a meaningful workspace path in file operation labels', () => {
    const result = describeTool('fs_write', 'en', {
      action: 'save_candidate',
      path: '/work/trainer.vsp3',
      candidate_ref: 'da2aa58a03eb46adb2c3e56f78914fec',
    })

    expect(result.title).toBe('Save .vsp3 /work/trainer.vsp3')
    expect(result.title).not.toContain('da2aa58a03eb46adb2c3e56f78914fec')
  })
})

describe('projectConversationTurns', () => {
  it('deduplicates ephemeral reasoning snapshots that match a durable reasoning event in the same turn', () => {
    const turns = projectConversationTurns({
      events: [
        {
          thread_id: 'th_1',
          seq: 1,
          type: 'user_message',
          payload: { text: 'Inspect wing' },
          run_id: 'run_1',
          created_at: '2026-12-17T00:00:00Z',
        },
        {
          thread_id: 'th_1',
          seq: 2,
          type: 'reasoning',
          payload: { text: 'Need to check dihedral and winglet seam.' },
          run_id: 'run_1',
          created_at: '2026-12-17T00:00:01Z',
        },
        {
          thread_id: 'th_1',
          seq: 3,
          type: 'assistant_message',
          payload: { content: 'Inspection complete.' },
          run_id: 'run_1',
          created_at: '2026-12-17T00:00:02Z',
        },
      ],
      reasoningSnapshots: [
        {
          id: 'rs:run_1:2:1',
          runId: 'run_1',
          anchorSeq: 2,
          text: 'Need to check dihedral and winglet seam.',
          durationMs: 420,
          createdAt: 1,
        },
      ],
      partialStopTexts: [],
      toolProgressByCallId: {},
      optimisticAnswers: {},
      runActive: false,
      locale: 'en',
    })
    expect(turns).toHaveLength(1)
    const thinkingSteps = turns[0].processSteps.filter((s) => s.kind === 'thinking')
    expect(thinkingSteps).toHaveLength(1)
    expect(thinkingSteps[0].text).toBe('Need to check dihedral and winglet seam.')
  })
})
