import { describe, expect, it } from 'vitest'
import { serializeWorkerError } from './workerErrors'

describe('isolated worker error serialization', () => {
  it('preserves structured detail instead of object coercion', () => {
    expect(serializeWorkerError({ code: 'BAD_SET', detail: 'Thin set is empty', solver_launches: 0 }))
      .toEqual({ code: 'BAD_SET', error: 'BAD_SET: Thin set is empty', retire: true, solver_launches: 0 })
  })

  it('keeps an explicitly recoverable failure warm', () => {
    expect(serializeWorkerError({ message: 'validation failed', retire: false }))
      .toEqual({ error: 'validation failed', retire: false })
  })
})
