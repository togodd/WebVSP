import { expect, test, vi } from 'vitest'
import { readReasoningEffort, useReasoning } from './reasoning'

test('uses the fast default for missing, invalid and unavailable storage', () => {
  expect(readReasoningEffort({ getItem: () => null })).toBe('none')
  expect(readReasoningEffort({ getItem: () => 'high' })).toBe('none')
  expect(readReasoningEffort({ getItem: () => { throw Error('storage disabled') } })).toBe('none')
})

test('persists the new choice for both composer and settings across reloads', () => {
  const stored = new Map<string, string>()
  const storage = { getItem: (key: string) => stored.get(key) ?? null, setItem: (key: string, value: string) => stored.set(key, value) }
  vi.stubGlobal('localStorage', storage)
  try {
    useReasoning.getState().setEffort('medium')
    expect(useReasoning.getState().effort).toBe('medium')
    expect(readReasoningEffort()).toBe('medium')
  } finally {
    useReasoning.setState({ effort: 'none' })
    vi.unstubAllGlobals()
  }
})
