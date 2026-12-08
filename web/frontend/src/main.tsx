import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import * as isolatedSweepApi from './agent/isolatedSweep'
import {
  engineStatFile,
  getEngineSessionId,
  openEngineModel,
  putEngineFile,
  readEngineFile,
  workspaceEngineFs,
} from './api/wasmEngine'
import './index.css'
import { base64ToBytes, bytesToBase64 } from './lib/crypto'
import { installBrowserReadApi } from './modeling/browserReadApi'
import { PartialImportNotice } from './PartialImportNotice'
import { runSyncScript } from './python/pythonBridge'
import { StudioApp } from './shell/StudioApp'

installBrowserReadApi()

// Explicitly opted-in entry point for the browser tests in web/frontend/scripts:
// user Python against the live page model. There is no product UI here.
if (['python', 'dualWasmProbe'].some(key => new URLSearchParams(window.location.search).get(key) === '1')) {
  ;(window as unknown as Record<string, unknown>).__webvspIsolated = isolatedSweepApi
  ;(window as unknown as Record<string, unknown>).__runPython = runSyncScript
  // Test seam for the Python file-I/O prototype: bytes cross the page boundary as
  // base64 so Playwright can pass them in and read them back.
  ;(window as unknown as Record<string, unknown>).__webvspFileIO = {
    put: (name: string, base64: string) => putEngineFile(name, base64ToBytes(base64)),
    read: async (path: string) => bytesToBase64(await readEngineFile(path)),
    // Only on the explicitly opted-in test page; works in built bundles without Vite source URLs.
    stat: engineStatFile,
    openModel: openEngineModel,
    sessionId: getEngineSessionId,
    ready: async () => { await workspaceEngineFs() },
  }
}

/**
 * OpenVSP runs on its own thread in this tab, which needs a cross-origin isolated page. Where the server doesn't send the headers (e.g. GitHub Pages), a service worker adds
 * them (public/coi-sw.js); the page reloads once it is in control.
 */
async function isolate(): Promise<boolean> {
  if (window.crossOriginIsolated) return true
  if (!('serviceWorker' in navigator)) return false
  const KEY = 'webvsp-coi-reload'
  try {
    await navigator.serviceWorker.register(`${import.meta.env.BASE_URL}coi-sw.js`)
    await navigator.serviceWorker.ready
    if (!sessionStorage.getItem(KEY)) {
      sessionStorage.setItem(KEY, '1')
      window.location.reload()
      return new Promise(() => {}) // reloading
    }
  } catch (err) {
    console.error('WebVSP: could not set up the page for OpenVSP', err)
  }
  sessionStorage.removeItem(KEY)
  return false
}

void isolate().then((ok) => {
  if (!ok) console.error('WebVSP: this page is not cross-origin isolated; OpenVSP cannot start')
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <StudioApp />
      <PartialImportNotice />
    </StrictMode>,
  )
})
