import { describe, expect, it } from 'vitest'
import { createSerialQueue } from './mutationQueue'

describe('createSerialQueue', () => {
  it('runs overlapping tasks one after another in call order', async () => {
    const enqueue = createSerialQueue()
    const order: string[] = []
    let active = 0
    let peak = 0
    const job = (name: string, ms: number) => enqueue(async () => {
      active += 1
      peak = Math.max(peak, active)
      order.push(`start:${name}`)
      await new Promise(resolve => setTimeout(resolve, ms))
      order.push(`end:${name}`)
      active -= 1
      return name
    })
    const results = await Promise.all([job('a', 30), job('b', 5), job('c', 1)])
    expect(results).toEqual(['a', 'b', 'c'])
    expect(peak).toBe(1)
    expect(order).toEqual(['start:a', 'end:a', 'start:b', 'end:b', 'start:c', 'end:c'])
  })

  it('keeps working after a task throws', async () => {
    const enqueue = createSerialQueue()
    await expect(enqueue(async () => { throw new Error('boom') })).rejects.toThrow('boom')
    await expect(enqueue(async () => 'ok')).resolves.toBe('ok')
  })
})
