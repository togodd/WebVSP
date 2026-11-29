export function isSandboxEntry(path) {
  return /\/(?:assets\/sandbox\.worker-[\w-]+\.js|src\/agent\/isolated\/sandbox\.worker\.ts)$/.test(path)
}

export function sandboxPolicy(origin, base = '/', dev = false) {
  const root = new URL(base, origin)
  const paths = ['assets/', 'pyodide/', ...(dev ? ['src/', 'node_modules/', '@vite/', '@id/'] : [])]
  return `default-src 'none'; script-src 'unsafe-eval' 'wasm-unsafe-eval' ${paths.map(path => new URL(path, root).href).join(' ')}; connect-src ${new URL('pyodide/', root).href}; worker-src 'none'; base-uri 'none'; form-action 'none'`
}
