const sha256 = async (bytes: ArrayBuffer | Uint8Array<ArrayBuffer>) =>
  Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)), byte => byte.toString(16).padStart(2, '0')).join('')

// Scope reuse to the actual browser build, not just the public OpenVSP release
// number (which stays the same for local rebuilds). Cache this per page load.
let buildDigest: Promise<string> | undefined
export function solverBuild() {
  const assets = new URL(import.meta.env.BASE_URL, window.location.href)
  return buildDigest ??= Promise.all(['wasm/vsp.wasm', 'wasm/vspaero.wasm', 'wasm/vsp.js', 'wasm/vsp_worker.wasm', 'wasm/vsp_worker.js', 'wasm/vspaero.js', 'program.worker.js'].map(async path => {
    const response = await fetch(new URL(path, assets))
    if (!response.ok) throw new Error(`Could not identify solver asset: ${path}`)
    return sha256(await response.arrayBuffer())
  })).then(digests => sha256(new TextEncoder().encode(digests.join(':')))).catch(error => {
    buildDigest = undefined
    throw error
  })
}
