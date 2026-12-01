/** Convert arbitrary worker failures into a bounded protocol-safe message. */

export interface WorkerFailure {
  error: string
  retire: boolean
  solver_launches?: number
}

export function serializeWorkerError(error: unknown): WorkerFailure {
  const record = error !== null && typeof error === 'object'
    ? error as Record<string, unknown>
    : undefined
  const retire = record?.retire === false ? false : true
  const launches = record?.solver_launches
  const solver_launches = typeof launches === 'number' && Number.isInteger(launches) && launches >= 0
    ? launches
    : undefined
  if (error instanceof Error) {
    return {
      error: `${error.message}${error.stack ? ` | ${error.stack.split('\n').slice(0, 3).join(' <- ')}` : ''}`,
      retire,
      ...(solver_launches === undefined ? {} : { solver_launches }),
    }
  }
  if (record) {
    for (const key of ['message', 'detail', 'error']) {
      const value = record[key]
      if (typeof value === 'string' && value.trim()) {
        const code = typeof record.code === 'string' && record.code.trim() ? `${record.code}: ` : ''
        return { error: `${code}${value}`.slice(0, 2000), retire, ...(solver_launches === undefined ? {} : { solver_launches }) }
      }
    }
    try {
      return {
        error: JSON.stringify(error).slice(0, 2000),
        retire,
        ...(solver_launches === undefined ? {} : { solver_launches }),
      }
    } catch {
      // Fall through to the primitive conversion below.
    }
  }
  return { error: String(error).slice(0, 2000), retire, ...(solver_launches === undefined ? {} : { solver_launches }) }
}
