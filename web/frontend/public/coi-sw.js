// Makes the page cross-origin isolated, which OpenVSP needs for its threads
// (SharedArrayBuffer). Static hosts like GitHub Pages can't send the headers themselves, so
// this service worker adds them to the site's own responses. Registered by main.tsx.
// Requests to other origins pass through untouched.
self.addEventListener('install', () => self.skipWaiting())
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()))

self.addEventListener('fetch', (event) => {
  const request = event.request
  if (new URL(request.url).origin !== self.location.origin) return
  if (request.cache === 'only-if-cached' && request.mode !== 'same-origin') return
  event.respondWith(
    fetch(request).then((response) => {
      if (response.status === 0) return response
      const headers = new Headers(response.headers)
      headers.set('Cross-Origin-Opener-Policy', 'same-origin')
      headers.set('Cross-Origin-Embedder-Policy', 'require-corp')
      headers.set('Cross-Origin-Resource-Policy', 'same-origin')
      const url = new URL(request.url)
      if (/\/assets\/sandbox\.worker-[\w-]+\.js$/.test(url.pathname)) {
        const base = new URL('../', url)
        headers.set('Content-Security-Policy', `default-src 'none'; script-src 'unsafe-eval' 'wasm-unsafe-eval' ${new URL('assets/', base).href} ${new URL('pyodide/', base).href}; connect-src ${new URL('pyodide/', base).href}; worker-src 'none'; base-uri 'none'; form-action 'none'`)
      }
      return new Response(response.body, { status: response.status, statusText: response.statusText, headers })
    }),
  )
})
