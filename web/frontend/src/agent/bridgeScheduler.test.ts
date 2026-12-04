import { expect, test } from 'vitest'
import { BridgeScheduler, bridgeLane } from './bridgeScheduler'

test('live transactions stay ordered while isolated jobs and cancellation proceed', async () => {
  const scheduler = new BridgeScheduler()
  let release!: () => void
  const blocking = new Promise<void>(resolve => { release = resolve })
  const events: string[] = []
  const first = scheduler.run('engineering_design_snapshot', async () => { events.push('capture'); await blocking; events.push('readback') })
  const second = scheduler.run('engineering_design_candidate_apply', async () => { events.push('apply') })
  await scheduler.run('engineering_design_candidate_create', async () => { events.push('candidate') })
  await scheduler.run('engineering_design_snapshot_read', async () => { events.push('cancel') })
  expect(events).toEqual(['capture', 'candidate', 'cancel'])
  release()
  await Promise.all([first, second])
  expect(events.slice(-2)).toEqual(['readback', 'apply'])
  expect(bridgeLane('unknown_write')).toBe('live')
})
