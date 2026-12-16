import { describe, expect, it } from 'vitest'
import { describeTool } from './projectConversationTurns'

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
