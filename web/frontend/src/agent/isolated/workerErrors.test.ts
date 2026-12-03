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

describe('sandbox CSP diagnostics', () => {
  it('preserves zero-execution evidence and the policy refusal', () => {
    const failure = serializeWorkerError(Object.assign(new Error('CSP missing'), {
      code: 'CSP_MISSING', stage: 'sandbox_init', retryable: false, effect_state: 'no_change',
      python_executions: 0, python_usage_verified: true, solver_launches: 0,
      solver_usage_verified: true, next_action: 'Fix the worker CSP',
      diagnostic: { effective_directive: 'connect-src', response_status: 200 },
    }))
    expect(failure).toMatchObject({
      code: 'CSP_MISSING', stage: 'sandbox_init', effect_state: 'no_change',
      python_executions: 0, python_usage_verified: true, solver_launches: 0,
      next_action: 'Fix the worker CSP',
      diagnostic: { effective_directive: 'connect-src', response_status: 200 },
    })
  })
})
