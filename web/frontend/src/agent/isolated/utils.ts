export const WORK = '/work'
export const BASE = '/work/case'
export const MESH = 'VSPAEROComputeGeometry'
export const SWEEP = 'VSPAEROSweep'
export const INT = 1,
  DOUBLE = 2,
  STRING = 3
export const encoder = new TextEncoder()
export const packet = (...values: (string | number)[]) =>
  `${values.length};${values
    .map((value) => {
      const text = String(value)
      return `${encoder.encode(text).length}:${text}`
    })
    .join('')}`
export const finite = (value: unknown): value is number =>
  typeof value === 'number' && Number.isFinite(value)
export const driverPattern =
  /^(?:Total)?(?:Span|ProjectedSpan|Area|AR|Chord|Taper|Sweep|Sweep_Location|Sec_Sweep|Sec_Sweep_Location|Dihedral|Twist|Twist_Location|Root_Chord|Tip_Chord|Avg_Chord|X_Rel_Location|X_Rel_Rotation|Y_Rel_Location|Y_Rel_Rotation|Z_Rel_Location|Z_Rel_Rotation|Length|Width|Height|XLocPercent|Ellipse_Width|Ellipse_Height|Camber|CamberLoc|ThickChord|CamberInputFlag|Diameter|Radius)$/i

export const near = (a: number, b: number, tolerance: number) => Math.abs(a - b) <= tolerance
export async function sha256(bytes: Uint8Array<ArrayBuffer>) {
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))
  return Array.from(digest, (value) => value.toString(16).padStart(2, '0')).join('')
}
