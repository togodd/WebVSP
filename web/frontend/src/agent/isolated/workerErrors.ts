import { utf8ByteLength } from '../../lib/packet'

/** JSON-safe failure fields shared by the isolated worker, pool and page bridge. */
export interface WorkerFailure {
  error: string
  retire: boolean
  code?: string
  stage?: 'preflight' | 'sandbox_init' | 'compute_geometry' | 'solver' | 'transport'
  retryable?: boolean
  effect_state?: 'no_change' | 'committed' | 'unknown'
  solver_launches?: number
  solver_usage_verified?: boolean
  analysis_launches?: number
  analysis_usage_verified?: boolean
  python_executions?: number
  python_usage_verified?: boolean
  next_action?: string
  diagnostic?: Record<string, unknown>
}

export function serializeWorkerError(error: unknown): WorkerFailure {
  const record = error && typeof error === 'object' ? error as Partial<WorkerFailure> & { message?: string; detail?: string } : {}
  const code = typeof record.code === 'string' ? record.code.slice(0, 64) : undefined
  const message = record.message || record.detail || record.error
  const failure: WorkerFailure = {
    error: (message ? (code && !(error instanceof Error) ? `${code}: ${message}` : message) : String(error)).slice(0, 2000),
    retire: record.retire !== false,
  }
  if (code) failure.code = code
  if (record.stage && ['preflight', 'sandbox_init', 'compute_geometry', 'solver', 'transport'].includes(record.stage)) failure.stage = record.stage
  if (typeof record.retryable === 'boolean') failure.retryable = record.retryable
  if (record.effect_state && ['no_change', 'committed', 'unknown'].includes(record.effect_state)) failure.effect_state = record.effect_state
  if (typeof record.solver_launches === 'number' && Number.isInteger(record.solver_launches) && record.solver_launches >= 0 && record.solver_launches <= 40) failure.solver_launches = record.solver_launches
  if (typeof record.solver_usage_verified === 'boolean') failure.solver_usage_verified = record.solver_usage_verified
  if (typeof record.analysis_launches === 'number' && Number.isInteger(record.analysis_launches) && record.analysis_launches >= 0 && record.analysis_launches <= 40) failure.analysis_launches = record.analysis_launches
  if (typeof record.analysis_usage_verified === 'boolean') failure.analysis_usage_verified = record.analysis_usage_verified
  if (typeof record.python_executions === 'number' && Number.isInteger(record.python_executions) && record.python_executions >= 0 && record.python_executions <= 40) failure.python_executions = record.python_executions
  if (typeof record.python_usage_verified === 'boolean') failure.python_usage_verified = record.python_usage_verified
  if (typeof record.next_action === 'string') failure.next_action = record.next_action.slice(0, 600)
  if (record.diagnostic && typeof record.diagnostic === 'object' && !Array.isArray(record.diagnostic)) {
    try {
      const encoded = JSON.stringify(record.diagnostic)
      failure.diagnostic = utf8ByteLength(encoded) <= 8192 ? JSON.parse(encoded) : { truncated: true }
    } catch {
      failure.diagnostic = { unavailable: true }
    }
  }
  return failure
}

export function geometryFailure(code: string, stage: 'preflight' | 'compute_geometry', message: string,
  next_action: string, diagnostic: Record<string, unknown>) {
  return Object.assign(new Error(message), { code, stage, retryable: false, effect_state: 'no_change',
    solver_launches: 0, solver_usage_verified: true, next_action, diagnostic, retire: false })
}
