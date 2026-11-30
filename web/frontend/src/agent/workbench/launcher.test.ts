import { beforeEach, expect, test } from 'vitest'
import { useAgentLauncher } from './launcher'

beforeEach(() => useAgentLauncher.setState({ pending: null }))

test('launch hands one draft to the workbench and consumes exactly that request', () => {
  useAgentLauncher.getState().launch('diagnose wing')
  const first = useAgentLauncher.getState().pending
  expect(first?.text).toBe('diagnose wing')
  useAgentLauncher.getState().launch('second')
  const second = useAgentLauncher.getState().pending
  expect(second?.seq).toBeGreaterThan(first!.seq)
  useAgentLauncher.getState().consume(first!.seq)
  expect(useAgentLauncher.getState().pending?.text).toBe('second')
  useAgentLauncher.getState().consume(second!.seq)
  expect(useAgentLauncher.getState().pending).toBeNull()
})
