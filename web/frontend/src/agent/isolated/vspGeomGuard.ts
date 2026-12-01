const MAX_SCAN_BYTES = 2 * 1024 * 1024
const FORBIDDEN = /(?:#\s*FACE ERROR|Faces have errors|PGFace Invalid|NumNodesInList:|VSPGEOM defined NumKuttaNodes)/i

/** Reject a VSPAERO geometry file contaminated by console text before launching the solver. */
export function vspGeomProblem(bytes: Uint8Array): string | null {
  if (!bytes.byteLength) return 'VSPAERO geometry mesh is empty.'
  const text = new TextDecoder().decode(bytes.subarray(0, Math.min(bytes.byteLength, MAX_SCAN_BYTES)))
  if (!/^\s*#\s*vspgeom\s+v[23]\b/.test(text)) {
    return 'VSPAERO geometry mesh has an invalid header.'
  }
  if (FORBIDDEN.test(text)) {
    return 'VSPAERO geometry mesh contains solver diagnostics or face-error text.'
  }
  return null
}
