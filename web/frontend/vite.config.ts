import react from '@vitejs/plugin-react'
import { resolve } from 'node:path'
import { defineConfig } from 'vite'

// Cross-origin isolation, for OpenVSP's threads (SharedArrayBuffer). Hosted copies get it
// from public/coi-sw.js instead, since static hosts can't send these headers.
const ISOLATION = {
  'Cross-Origin-Opener-Policy': 'same-origin',
  'Cross-Origin-Embedder-Policy': 'require-corp',
  'Cross-Origin-Resource-Policy': 'cross-origin',
}

export default defineConfig({
  // Relative asset paths: the same build works at / and under a sub-path
  // (e.g. https://<user>.github.io/WebVSP/).
  base: './',
  plugins: [react(), {
    name: 'python-sandbox-policy',
    configureServer(server) { server.middlewares.use(sandboxPolicy) },
    configurePreviewServer(server) { server.middlewares.use(sandboxPolicy) },
  }],
  build: { rollupOptions: { input: { main: resolve(import.meta.dirname, 'index.html'), sandbox: resolve(import.meta.dirname, 'sandbox.html') } } },
  preview: { headers: ISOLATION },
  server: { headers: ISOLATION },
})

function sandboxPolicy(req: { url?: string; headers: { host?: string } }, res: { setHeader(name: string, value: string): unknown; end(body: string): unknown }, next: () => void) {
  if (req.url === '/sandbox-role' && process.env.WEBVSP_STATIC_SANDBOX === '1') { res.end('webvsp-static-sandbox-v1'); return }
  if (/sandbox\.worker(?:[.-]|\.ts)/.test(req.url ?? '')) {
    const source = `http://${req.headers.host}`
    res.setHeader('Content-Security-Policy', `default-src 'none'; script-src 'unsafe-eval' 'wasm-unsafe-eval' ${source}/src/ ${source}/node_modules/ ${source}/@vite/ ${source}/@id/ ${source}/assets/ ${source}/pyodide/; connect-src ${source}/pyodide/; worker-src 'none'; base-uri 'none'; form-action 'none'`)
  }
  next()
}
