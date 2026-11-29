/** Per-request measurements. Never collect arguments, replies, or unrelated GUI work. */
export interface NativeJobMeasurement {
  native_jobs: number
  native_wait_ms: number
}

export function measureNativeJob<T>(measurement: NativeJobMeasurement | undefined, submit: () => Promise<T>): Promise<T> {
  if (!measurement) return submit()
  const start = performance.now()
  measurement.native_jobs++
  const finish = () => { measurement.native_wait_ms += performance.now() - start }
  try {
    return submit().finally(finish)
  } catch (error) {
    finish()
    throw error
  }
}
