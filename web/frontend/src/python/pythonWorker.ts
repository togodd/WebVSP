/// <reference lib="webworker" />
import type { PyodideInterface } from 'pyodide'
import { mountSharedWorkspace } from './sharedFsMount'
import liveFacade from './python/openvsp_live.py?raw'
import liveApiTable from './python/live_api_table.py?raw'
import enumTable from './python/enum_table.py?raw'
import exampleConstants from './python/Constants.py?raw'
import liveImports from './python/live_imports.py?raw'
import webvspFiles from './python/webvsp_files.py?raw'
import vspkit from './python/vspkit.py?raw'
import vspkitCore from './python/vspkit_core.py?raw'
import vspkitAirfoilCoords from './python/vspkit_airfoil_coords.py?raw'
import vspkitAirfoil from './python/vspkit_airfoil.py?raw'
import vspkitAirfoilPresets from './python/vspkit_airfoil_presets.py?raw'
import vspkitCatalog from './python/vspkit_catalog.py?raw'
import vspkitBodies from './python/vspkit_bodies.py?raw'
import vspkitGeometry from './python/vspkit_geometry.py?raw'
import vspkitAero from './python/vspkit_aero.py?raw'
import vspkitInspect from './python/vspkit_inspect.py?raw'
import vspkitConfiguration from './python/vspkit_configuration.py?raw'
import vspkitStudies from './python/vspkit_studies.py?raw'
import vspkitComponents from './python/vspkit_components.py?raw'
import vspkitAssemblies from './python/vspkit_assemblies.py?raw'
// Bundled upstream files keep the src/python_api package layout so gaps stay visible.
import openvspUtilities from './python/packages/openvsp/openvsp/utilities.py?raw'
import openvspDegenParser from './python/packages/openvsp/openvsp/degen_geom_parse.py?raw'
import openvspPatches from './python/packages/openvsp/openvsp/surface_patches.py?raw'
import degenInit from './python/packages/degen_geom/degen_geom/__init__.py?raw'
import degenModule from './python/packages/degen_geom/degen_geom/degen_geom.py?raw'
import utilitiesInit from './python/packages/utilities/utilities/__init__.py?raw'
import utilitiesFiles from './python/packages/utilities/utilities/files.py?raw'
import utilitiesUnits from './python/packages/utilities/utilities/units.py?raw'
import utilitiesTransformations from './python/packages/utilities/utilities/transformations.py?raw'
import utilitiesUberlogging from './python/packages/utilities/utilities/uberlogging.py?raw'
import utilitiesWtUtil from './python/packages/utilities/utilities/wt_util.py?raw'
import utilitiesAtmosphere from './python/packages/utilities/utilities/atmosphere.py?raw'
import utilitiesRotor from './python/packages/utilities/utilities/simple_rotor_calcs.py?raw'

const scope = self as unknown as DedicatedWorkerGlobalScope
const MAX_BYTES = 64 * 1024
// Native vector APIs such as GetAirfoilUpperPnts can legitimately return a
// dense 300+ point surface. Keep this read-only path bounded but large enough
// that users do not have to split ordinary airfoil validation calls.
const LIVE_API_BYTES = 1024 * 1024
// Bulk reads include patch matrices, DegenGeom lists and complete parameter catalogues.
const RESULTS_BYTES = 8 * 1024 * 1024
const RESPONSE_HEADER_BYTES = 8
let nextId = 0
// Only completed requests return their buffer to the pool. A timed-out request
// permanently loses ownership, so a delayed page response cannot corrupt a
// later request even though the buffer itself remains alive in the page.
const responseBuffers = new Map<number, SharedArrayBuffer>()

type BridgeStats = {
  calls: number
  waitMs: number
  responseBytes: number
  byOp: Record<string, { calls: number; waitMs: number; bytes: number }>
}

type RunProfile = BridgeStats & { elapsedMs: number }

const bridgeStats: BridgeStats = { calls: 0, waitMs: 0, responseBytes: 0, byOp: {} }

function resetBridgeStats(): void {
  bridgeStats.calls = 0
  bridgeStats.waitMs = 0
  bridgeStats.responseBytes = 0
  bridgeStats.byOp = {}
}

function getBridgeStats(reset = false): BridgeStats {
  const snapshot: BridgeStats = {
    calls: bridgeStats.calls,
    waitMs: bridgeStats.waitMs,
    responseBytes: bridgeStats.responseBytes,
    byOp: Object.fromEntries(Object.entries(bridgeStats.byOp).map(([op, stat]) => [op, { ...stat }])),
  }
  if (reset) resetBridgeStats()
  return snapshot
}

function request(op: string, args: string): string | Uint8Array {
  const capacity = (op === 'live_api' || op === 'live_api_batch' || op === 'geom_parm_ids') ? LIVE_API_BYTES
    : op.startsWith('live_result') || op === 'live_find_geom_parms' ? RESULTS_BYTES
    : MAX_BYTES
  const buffer = responseBuffers.get(capacity) ?? new SharedArrayBuffer(RESPONSE_HEADER_BYTES + capacity)
  responseBuffers.delete(capacity) // This request owns it until a valid response arrives.
  const control = new Int32Array(buffer, 0, 2)
  Atomics.store(control, 0, 0)
  Atomics.store(control, 1, 0)
  scope.postMessage({ type: 'request', id: ++nextId, op, args, buffer, capacity })
  const started = performance.now()
  // A VSPAERO solver run blocks OpenVSP's thread for as long as the model needs;
  // the page stays responsive because it keeps draining the engine meanwhile.
  const budget = op === 'timeout_test' || op === 'timeout_real_test' ? 20 : op === 'live_analysis_run' ? 30 * 60_000 : 60_000
  const state = Atomics.wait(control, 0, 0, budget)
  const waitMs = performance.now() - started
  bridgeStats.calls += 1
  bridgeStats.waitMs += waitMs
  const stat = bridgeStats.byOp[op] ?? (bridgeStats.byOp[op] = { calls: 0, waitMs: 0, bytes: 0 })
  stat.calls += 1
  stat.waitMs += waitMs
  if (state === 'timed-out' && Atomics.compareExchange(control, 0, 0, 2) === 0) {
    if (op !== 'timeout_test') scope.postMessage({ type: 'abandon' })
    throw new Error('Synchronous probe request timed out; do not retry a dispatched write')
  }
  if (Atomics.load(control, 0) !== 1) throw new Error('Invalid synchronous probe response')
  const signedSize = Atomics.load(control, 1)
  const size = Math.abs(signedSize)
  if (size > capacity) throw new Error('Invalid response size')
  bridgeStats.responseBytes += size
  stat.bytes += size
  const copy = Uint8Array.from(new Uint8Array(buffer, RESPONSE_HEADER_BYTES, size))
  responseBuffers.set(capacity, buffer)
  if (signedSize < 0) return copy
  // TextDecoder rejects shared-backed views in Chromium; copy into an ordinary buffer.
  return new TextDecoder('utf-8', { fatal: true }).decode(copy)
}

async function setupLive(pyodide: PyodideInterface): Promise<void> {
  await pyodide.loadPackage(['numpy', 'six'], { checkIntegrity: true })
  for (const dir of ['/sync-live/openvsp', '/sync-live/utilities', '/sync-live/degen_geom']) pyodide.FS.mkdirTree(dir)
  for (const [name, content] of Object.entries({
    // The facade takes the desktop package's import name; every other file is
    // written under the same relative path it has in src/python_api/packages.
    'openvsp/__init__.py': liveFacade,
    'live_api_table.py': liveApiTable,
    'enum_table.py': enumTable,
    // Example scripts do `import Constants`; keep it importable at top level.
    'Constants.py': exampleConstants,
    'vspkit.py': vspkit,
    'vspkit_core.py': vspkitCore,
    'vspkit_airfoil_coords.py': vspkitAirfoilCoords,
    'vspkit_airfoil.py': vspkitAirfoil,
    'vspkit_airfoil_presets.py': vspkitAirfoilPresets,
    'vspkit_catalog.py': vspkitCatalog,
    'vspkit_bodies.py': vspkitBodies,
    'vspkit_geometry.py': vspkitGeometry,
    'vspkit_aero.py': vspkitAero,
    'vspkit_inspect.py': vspkitInspect,
    'vspkit_configuration.py': vspkitConfiguration,
    'vspkit_studies.py': vspkitStudies,
    'vspkit_components.py': vspkitComponents,
    'vspkit_assemblies.py': vspkitAssemblies,
    'openvsp/utilities.py': openvspUtilities,
    'openvsp/degen_geom_parse.py': openvspDegenParser,
    'openvsp/surface_patches.py': openvspPatches,
    'degen_geom/__init__.py': degenInit,
    'degen_geom/degen_geom.py': degenModule,
    'utilities/__init__.py': utilitiesInit,
    'utilities/files.py': utilitiesFiles,
    'utilities/units.py': utilitiesUnits,
    'utilities/transformations.py': utilitiesTransformations,
    'utilities/uberlogging.py': utilitiesUberlogging,
    'utilities/wt_util.py': utilitiesWtUtil,
    'utilities/atmosphere.py': utilitiesAtmosphere,
    'utilities/simple_rotor_calcs.py': utilitiesRotor,
  })) pyodide.FS.writeFile(`/sync-live/${name}`, content)
  pyodide.FS.writeFile('/sync-live/webvsp_files.py', webvspFiles)
  pyodide.runPython("import sys\nif '/sync-live' not in sys.path: sys.path.insert(0, '/sync-live')")
  pyodide.runPython(liveImports)
  // Accept the short module spelling used by many OpenVSP scripts and bridge
  // the NumPy 2 trapz removal without changing numerical behavior.
  pyodide.runPython(`
import sys
import numpy as _webvsp_numpy
import openvsp as _webvsp_openvsp
import vspkit as _webvsp_vspkit
sys.modules.setdefault('vsp', _webvsp_openvsp)
sys.modules.setdefault('vk', _webvsp_vspkit)
if not hasattr(_webvsp_numpy, 'trapz') and hasattr(_webvsp_numpy, 'trapezoid'):
    _webvsp_numpy.trapz = _webvsp_numpy.trapezoid
`)
}

// Optional scientific stack. The wheels are vendored and served same-origin but
// installed on demand: SciPy is ~14 MB, Matplotlib ~10 MB with its dependencies,
// pandas ~5 MB, and most sessions never touch them. The trigger is a static scan
// of the submitted code for the modules each package provides.
const OPTIONAL_PACKAGES = [
  { pkg: 'scipy', size: '14 MB', modules: ['scipy', 'ambiance', 'vspkit.trim', 'utilities.atmosphere', 'utilities.simple_rotor_calcs'] },
  { pkg: 'matplotlib', size: '10 MB', modules: ['matplotlib', 'mpl_toolkits', 'openvsp.surface_patches', 'degen_geom.degen_geom', 'Constants'] },
  { pkg: 'pandas', size: '5 MB', modules: ['pandas'] },
]
const MODULE_SCAN_PRELUDE = `
import ast

def _webvsp_import_roots(source):
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == 'trim':
            roots.add('vspkit.trim')
        if isinstance(node, ast.Import):
            for alias in node.names:
                roots.add(alias.name)
                roots.add(alias.name.split('.')[0])
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            parts = node.module.split('.')
            roots.add(node.module)
            # Keep the top-level package too: a from-import of scipy.optimize must
            # still match the package named scipy.
            roots.add(parts[0])
            roots.add(parts[0] if len(parts) == 1 else parts[0] + '.' + parts[1])
            for alias in node.names:
                roots.add(node.module + '.' + alias.name)
    return roots

_webvsp_import_roots(code)
`

const optionalInstalls = new Map<string, Promise<void>>()

/** Install one vendored optional package once; console and script modes share it. */
function ensureOptional(pyodide: PyodideInterface, pkg: string): Promise<void> {
  let install = optionalInstalls.get(pkg)
  if (!install) {
    install = pyodide
      .loadPackage([pkg], { checkIntegrity: true })
      .then(() => undefined)
      .catch((err) => {
        optionalInstalls.delete(pkg)
        throw err
      })
    optionalInstalls.set(pkg, install)
  }
  return install
}

async function importedRoots(pyodide: PyodideInterface, code: string): Promise<Set<string>> {
  const scope = pyodide.runPython('{}')
  try {
    scope.set('code', code)
    const roots = await pyodide.runPythonAsync(MODULE_SCAN_PRELUDE, { globals: scope })
    try { return new Set(roots.toJs() as string[]) } finally { roots.destroy?.() }
  } finally {
    scope.destroy()
  }
}

/** Install every optional package the submitted code imports. */
async function ensureImportedPackages(pyodide: PyodideInterface, code: string): Promise<void> {
  const roots = await importedRoots(pyodide, code)
  const wanted = OPTIONAL_PACKAGES.filter(entry => entry.modules.some(name => roots.has(name)))
  for (const entry of wanted) await ensureOptional(pyodide, entry.pkg)
  if (roots.has('ambiance')) {
    const wheel = new URL('ambiance-1.3.1-py3-none-any.whl', packageAssets).href
    await ensureOptional(pyodide, wheel)
  }
}

/** Map an "No module named" message onto the optional package that provides it. */
function missingOptionalPackage(text: string): { pkg: string, size: string } | null {
  const match = /No module named '([^']+)'/.exec(text)
  if (!match) return null
  const moduleName = match[1]
  const root = moduleName.split('.')[0]
  const entry = OPTIONAL_PACKAGES.find(item => item.modules.some(name => name === moduleName || name.split('.')[0] === root))
  return entry ? { pkg: entry.pkg, size: entry.size } : null
}

async function runConsole(pyodide: PyodideInterface, message: ConsoleMessage): Promise<void> {
  const id = message.id ?? 0
  const out: string[] = []
  const started = performance.now()
  if (message.profile) resetBridgeStats()
  const globals = sandbox ? pyodide.runPython("{'__name__': '__main__', '__file__': '/work/candidate.py'}") : undefined
  try {
    if (globals) pyodide.runPython('import openvsp as vsp, vspkit as vk', { globals })
    await ensureImportedPackages(pyodide, message.code ?? '')
    // Scripts commonly derive paths from __file__; give console code one under
    // the workspace and keep __name__ as __main__ so `if __name__ == ...` runs.
    pyodide.globals.set('__file__', '/work/console.py')
    pyodide.globals.set('__name__', '__main__')
    pyodide.setStdout({ batched: (text) => { if (out.join('\n').length < 64_000) out.push(text.slice(0, 16_000)) } })
    pyodide.setStderr({ batched: (text) => { if (out.join('\n').length < 64_000) out.push(text.slice(0, 16_000)) } })
    const value = await pyodide.runPythonAsync(message.code ?? '', globals ? { globals } : undefined)
    let text: string
    try { text = value === undefined || value === null ? '' : String(value).slice(0, 64_000) } catch { text = '' }
    try { value?.destroy?.() } catch { /* best effort */ }
    const profile: RunProfile | undefined = message.profile ? { ...getBridgeStats(), elapsedMs: performance.now() - started } : undefined
    scope.postMessage({ type: 'result', id, ok: true, value: text, stdout: out.join('\n'), profile })
  } catch (error) {
    const profile: RunProfile | undefined = message.profile ? { ...getBridgeStats(), elapsedMs: performance.now() - started } : undefined
    let text = error instanceof Error ? error.message : String(error)
    if (/KeyboardInterrupt/.test(text)) {
      suppressInterruptErrorUntil = performance.now() + 250
    }
    if (sandbox && /AttributeError|TypeError/.test(text)) {
      const hintScope = pyodide.runPython('{}')
      try {
        hintScope.set('error_text', text)
        const hint = pyodide.runPython('import vspkit; vspkit.api_hint(error_text)', { globals: hintScope })
        if (hint) text += `\n${String(hint)}`
      } catch { /* preserve the original failure when diagnostics are unavailable */ }
      finally { hintScope.destroy() }
    }
    // A dynamic import can fail after native/file writes. Never replay a script
    // to repair an import; the caller must inspect those effects first.
    const missing = missingOptionalPackage(text)
    if (missing) text += `\nDeclare an explicit import for ${missing.pkg} (${missing.size}) before execution. The script was not retried; inspect earlier effects.`
    scope.postMessage({ type: 'result', id, ok: false, error: text, stdout: out.join('\n'), profile })
  } finally {
    if (activeInterruptBuffer) Atomics.store(activeInterruptBuffer, 0, 0)
    globals?.destroy()
    try {
      pyodide.runPython("import sys, gc\n_plt = sys.modules.get('matplotlib.pyplot')\nif _plt is not None:\n    _plt.close('all')\ngc.collect()")
    } catch { /* cleanup is best effort after a failed script */ }
  }
}

type ConsoleMessage = { assets?: string; mode?: 'script' | 'console'; sandbox?: boolean; script?: string; type?: string; id?: number; code?: string; profile?: boolean; value?: unknown; error?: string; interruptBuffer?: Int32Array }
let consoleReady: PyodideInterface | null = null
let activeInterruptBuffer: Int32Array | null = null
let suppressInterruptErrorUntil = 0
let sandbox = false
let packageAssets = ''

// Pyodide's webloop re-throws KeyboardInterrupt (a BaseException) both to the
// runPythonAsync promise AND to the worker error hook. Suppress only the
// duplicate worker error event when the user deliberately requested SIGINT.
scope.addEventListener('error', (ev) => {
  const expected =
    (activeInterruptBuffer !== null && Atomics.load(activeInterruptBuffer, 0) === 2) ||
    performance.now() <= suppressInterruptErrorUntil
  if (expected && /KeyboardInterrupt/.test(String(ev.message || ev.error || ''))) {
    ev.preventDefault()
  }
})
scope.addEventListener('unhandledrejection', (ev) => {
  const expected =
    (activeInterruptBuffer !== null && Atomics.load(activeInterruptBuffer, 0) === 2) ||
    performance.now() <= suppressInterruptErrorUntil
  if (expected && /KeyboardInterrupt/.test(String(ev.reason || ''))) {
    ev.preventDefault()
  }
})

export function handlePythonMessage(event: MessageEvent<ConsoleMessage>) {
  if (event.data.type === 'run' && consoleReady) {
    void runConsole(consoleReady, event.data)
    return
  }
  void (async () => {
    sandbox = event.data.sandbox === true
    const base = event.data.assets
    if (!base) throw new Error('Missing Pyodide asset base')
    packageAssets = base
    const url = new URL('pyodide.mjs', base).href
    const { loadPyodide } = await import(/* @vite-ignore */ url) as { loadPyodide: (options: { indexURL: string }) => Promise<PyodideInterface> }
    const pyodide = await loadPyodide({ indexURL: base })
    if (event.data.interruptBuffer instanceof Int32Array && typeof pyodide.setInterruptBuffer === 'function') {
      activeInterruptBuffer = event.data.interruptBuffer
      pyodide.setInterruptBuffer(activeInterruptBuffer)
    }
    pyodide.registerJsModule('sync_bridge', { request })
    if (event.data.mode === 'console') {
      await setupLive(pyodide)
      mountSharedWorkspace(pyodide.FS, scope)
      if (!sandbox) pyodide.runPython('import openvsp as vsp, vspkit as vk')
      consoleReady = pyodide
      scope.postMessage({ type: 'ready' })
      return
    }
    if (event.data.mode === 'script') {
      await setupLive(pyodide)
      mountSharedWorkspace(pyodide.FS, scope)
      const script = event.data.script ?? ''
      // Script mode is the "paste a script" path, so it needs the same __file__
      // as the console: upstream examples derive paths from it.
      pyodide.globals.set('__file__', '/work/script.py')
      pyodide.globals.set('__name__', '__main__')
      await ensureImportedPackages(pyodide, script)
      const value = await pyodide.runPythonAsync(script)
      let text: string
      try { text = JSON.stringify(value) } catch { text = String(value) }
      scope.postMessage({ type: 'done', value: text })
      return
    }
    throw new Error('Unsupported Python worker mode')
  })().catch((error: unknown) => scope.postMessage({ type: 'failed', error: error instanceof Error ? error.message : String(error) }))
}
scope.onmessage = handlePythonMessage
