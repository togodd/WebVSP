/** Type guard for non-null, non-array plain objects. */
export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** Coerce an unknown value to a plain object record (or an empty object). */
export function asRecord(value: unknown): Record<string, unknown> {
  return isRecord(value) ? value : {}
}
