import { WORKSPACE_ROOT } from '../../api/workspacePath'
import { encodePacket } from '../../lib/packet'

export const WORK = WORKSPACE_ROOT
export const BASE = `${WORKSPACE_ROOT}/case`
export const MESH = 'VSPAEROComputeGeometry'
export const SWEEP = 'VSPAEROSweep'
export const INT = 1,
  DOUBLE = 2,
  STRING = 3
export const packet = (...values: (string | number)[]) => encodePacket(values)
export const finite = (value: unknown): value is number =>
  typeof value === 'number' && Number.isFinite(value)
export const driverPattern =
  /^(?:Total)?(?:Span|ProjectedSpan|Area|AR|Chord|Taper|Sweep|Sweep_Location|Sec_Sweep|Sec_Sweep_Location|Dihedral|Twist|Twist_Location|Root_Chord|Tip_Chord|Avg_Chord|X_Rel_Location|X_Rel_Rotation|Y_Rel_Location|Y_Rel_Rotation|Z_Rel_Location|Z_Rel_Rotation|Length|Width|Height|XLocPercent|Ellipse_Width|Ellipse_Height|Camber|CamberLoc|ThickChord|CamberInputFlag|Diameter|Radius)$/i

export const near = (a: number, b: number, tolerance: number) => Math.abs(a - b) <= tolerance
