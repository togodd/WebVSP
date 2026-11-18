import { beforeEach, describe, expect, it, vi } from 'vitest'
import { dismissPartialImport, notifyPartialImport, usePartialImportNotice } from './partialImportNotice'
import { notifyFileError, useFileNotice } from './fileNotice'

beforeEach(() => { usePartialImportNotice.setState({ notices: [] }) })

describe('partial import warning', () => {
  it('keeps a warning after ordinary timed notices expire and allows dismissal', () => {
    vi.useFakeTimers()
    try {
      notifyPartialImport()
      notifyPartialImport()
      const ids = usePartialImportNotice.getState().notices
      notifyFileError({ kind: 'error', operation: 'open' })
      expect(useFileNotice.getState().notice).not.toBeNull()
      vi.advanceTimersByTime(11000)
      expect(useFileNotice.getState().notice).toBeNull()
      expect(usePartialImportNotice.getState().notices).toEqual(ids)
      expect(ids).toHaveLength(1)
      dismissPartialImport(ids[0]); expect(usePartialImportNotice.getState().notices).toEqual([])
    } finally { vi.useRealTimers() }
  })
  it('coalesces repeated warnings and ignores stale dismissals under pressure', () => {
    notifyPartialImport()
    const oldId = usePartialImportNotice.getState().notices[0]
    for (let i = 0; i < 10000; i++) notifyPartialImport()
    const current = usePartialImportNotice.getState().notices
    expect(current).toHaveLength(1)
    expect(current[0]).toBeGreaterThan(oldId)
    dismissPartialImport(oldId)
    expect(usePartialImportNotice.getState().notices).toEqual(current)
    dismissPartialImport(current[0])
    expect(usePartialImportNotice.getState().notices).toEqual([])
  })
  it('isolates each throwing subscriber, preserves order and supports unsubscribe', () => {
    const calls: string[] = []
    const first = usePartialImportNotice.subscribe(() => { calls.push('bad-1'); throw Error('bad') })
    const second = usePartialImportNotice.subscribe(() => { calls.push('good') })
    const third = usePartialImportNotice.subscribe(() => { calls.push('bad-2'); throw Error('bad') })
    try {
      expect(() => { notifyPartialImport(); notifyPartialImport() }).not.toThrow()
      expect(calls).toEqual(['bad-1', 'good', 'bad-2', 'bad-1', 'good', 'bad-2'])
      first(); second(); third()
      notifyPartialImport()
      expect(calls).toHaveLength(6)
    } finally { first(); second(); third() }
  })
})
