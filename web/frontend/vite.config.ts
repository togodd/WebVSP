import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
// @ts-expect-error Build helper is shared with the Node policy contract tests.
import { isSandboxEntry, sandboxPolicy } from './scripts/build/sandbox-policy.mjs'

// Cross-origin isolation, for OpenVSP's threads (SharedArrayBuffer). Hosted copies get it
// from public/coi-sw.js instead, since static hosts can't send these headers.
const ISOLATION = {
  'Cross-Origin-Opener-Policy': 'same-origin',
  'Cross-Origin-Embedder-Policy': 'require-corp',
}

function vendorChunk(id: string) {
  const packageName = id.match(/\/node_modules\/((?:@[^/]+\/)?[^/]+)/)?.[1]
  if (!packageName) return
  if (/^(?:three|three-stdlib|@react-three\/(?:fiber|drei))$/.test(packageName)) return 'vendor-three'
  if (/^@(?:codemirror|lezer)\//.test(packageName)) return 'vendor-codemirror'
  if (/^(?:react-markdown$|unified$|remark-|mdast-|micromark|hast-)/.test(packageName)) return 'vendor-markdown'
  if (/^(?:react|react-dom|scheduler|zustand)$/.test(packageName)) return 'vendor-react'
}

export default defineConfig({
  // Relative asset paths: the same build works at / and under a sub-path
  // (e.g. https://<user>.github.io/WebVSP/).
  base: './',
  define: process.env.SAME_ORIGIN === '1' ? {
    'import.meta.env.VITE_WEBVSP_AGENT_SAME_ORIGIN': JSON.stringify('1'),
  } : {},
  plugins: [react(), {
    name: 'isolated-python-policy',
    configureServer(server) {
      server.middlewares.use((request, response, next) => {
        const url = new URL(request.url ?? '/', `http://${request.headers.host ?? 'localhost'}`)
        if (isSandboxEntry(url.pathname)) response.setHeader('Content-Security-Policy', sandboxPolicy(url.origin, '/', true))
        next()
      })
    },
    configurePreviewServer(server) {
      server.middlewares.use((request, response, next) => {
        const url = new URL(request.url ?? '/', `http://${request.headers.host ?? 'localhost'}`)
        if (isSandboxEntry(url.pathname)) response.setHeader('Content-Security-Policy', sandboxPolicy(url.origin))
        next()
      })
    },
  }],
  // Windows 7 caps Chrome at version 109; pin JS and CSS targets explicitly
  // because Vite 8 otherwise targets Chrome 111.
  build: {
    target: 'chrome109',
    cssTarget: 'chrome109',
    cssCodeSplit: false,
    rollupOptions: { output: { manualChunks: vendorChunk } },
  },
  preview: { headers: ISOLATION },
  server: { headers: ISOLATION },
})
