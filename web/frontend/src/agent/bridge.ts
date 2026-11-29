/**
 * The page side of the host bridge: run API calls the agent asks for.
 *
 * The page owns the engine and the Python bridge. This module connects to the
 * agent backend over a WebSocket and executes each requested `vsp.*` call in the
 * existing Python session, so the agent operates the same model the user sees.
 */
import { runInConsole } from '../dualWasmProbe/pythonConsole'
import { getEngineSessionId } from '../api/wasmEngine'
import { runEngineeringRead } from './engineeringBridge'
import { GEOMETRY_INSPECT_V1_ROUTE } from './geometryInspect'
import { runAgentAnalysis } from './analysisBridge'
import { runAgentDesign } from './designBridge'
import { runAgentWorkspace, type BrowserRunTarget } from './workspaceBridge'
import { useAgent } from './store'
import { agentBase } from './api'

export interface BridgeOptions {
  url?: string
  onStatus?: (connected: boolean) => void
}

const PRELUDE = [
  'import base64, contextlib, io, json, inspect',
  'import openvsp as vsp',
  '',
  'def __bridge_python(code):',
  '    buffer = io.StringIO()',
  '    namespace = {"vsp": vsp, "__name__": "__main__"}',
  '    try:',
  '        with contextlib.redirect_stdout(buffer):',
  '            try:',
  "                value = eval(compile(code, '<agent>', 'eval'), namespace)",
  '            except SyntaxError:',
  "                exec(compile(code, '<agent>', 'exec'), namespace)",
  '                value = None',
  "        return {'ok': True, 'stdout': buffer.getvalue(), 'value': value}",
  '    except Exception as error:',
  "        return {'ok': False, 'stdout': buffer.getvalue(), 'error': str(error)}",
  '',
  'def __bridge_call(api, args):',
  "    if api == 'run_python':",
  "        return __bridge_python(args['code'])",
  "    if api == 'model_snapshot':",
  '        geoms = []',
  '        for geom_id in vsp.FindGeoms():',
  "            geoms.append({'id': geom_id, 'name': vsp.GetGeomName(geom_id),",
  "                          'type': vsp.GetGeomTypeName(geom_id)})",
  "        return {'geoms': geoms, 'count': len(geoms)}",
  "    if api == 'query_params':",
  '        out = {}',
  "        for name, group in (('TotalSpan', 'WingGeom'), ('TotalArea', 'WingGeom'),",
  "                            ('Length', 'Design'), ('Diameter', 'Design')):",
  "            pid = vsp.FindParm(args['geom_id'], name, group)",
  "            if pid:",
  "                out[group + '.' + name] = {'value': vsp.GetParmVal(pid), 'group': group, 'name': name}",
  "        try:",
  "            sections = vsp.GetXSecIDVec(vsp.GetXSecSurf(args['geom_id'], 0))",
  "        except Exception:",
  "            sections = []",
  "        for index, section in enumerate(sections):",
  "            for name in ('Sweep', 'Root_Chord', 'Tip_Chord', 'Span'):",
  "                pid = vsp.FindParm(section, name, 'XSec')",
  "                if pid:",
  "                    out['XSec.' + name + '#' + str(index)] = {'value': vsp.GetParmVal(pid), 'group': 'XSec', 'name': name, 'index': index}",
  "        return out",
  "    if api == 'set_geom_parm':",
  "        key = args['key']",
  "        value = args['value']",
  "        geom_id = args['geom_id']",
  "        pid = ''",
  "        if key.startswith('XSec.'):",
  "            name, index = key[5:].split('#')",
  "            sections = vsp.GetXSecIDVec(vsp.GetXSecSurf(geom_id, 0))",
  "            pid = vsp.FindParm(sections[int(index)], name, 'XSec')",
  "        else:",
  "            group, name = key.split('.', 1)",
  "            pid = vsp.FindParm(geom_id, name, group)",
  "        if pid:",
  "            vsp.SetParmValByID(pid, value)",
  "            vsp.Update()",
  "        return vsp.GetParmVal(pid) if pid else None",
  "    if api == 'read_work_file':",
  "        with open(args['path'], 'rb') as handle:",
  '            return base64.b64encode(handle.read()).decode()',
  "    if api == 'set_wing_sections':",
  "        surf = vsp.GetXSecSurf(args['geom_id'], 0)",
  "        sections = vsp.GetXSecIDVec(surf)",
  "        for section in sections:",
  "            for name in ('Root_Chord', 'Tip_Chord'):",
  "                pid = vsp.FindParm(section, name, 'XSec')",
  "                if pid: vsp.SetParmValByID(pid, args['chord'])",
  "        for section in sections:",
  "            pid = vsp.FindParm(section, 'Span', 'XSec')",
  "            if pid: vsp.SetParmValByID(pid, args['span'] / 2.0)",
  "            if 'sweep' in args:",
  "                sweep = vsp.FindParm(section, 'Sweep', 'XSec')",
  "                if sweep: vsp.SetParmValByID(sweep, args['sweep'])",
  "        return len(sections)",
  "    if api == 'set_xsec_size':",
  "        try:",
  "            surf = vsp.GetXSecSurf(args['geom_id'], 0)",
  "            sections = vsp.GetXSecIDVec(surf) if surf else []",
  "        except Exception:",
  "            return 0",
  "        for section in sections:",
  "            vsp.SetXSecWidthHeight(section, args['width'], args['height'])",
  "        return len(sections)",
  "    if api == 'set_named_parm':",
  "        pid = vsp.FindParm(args['container'], args['name'], args['group'])",
  "        if not pid:",
  "            raise LookupError(args['group'] + '/' + args['name'] + ' not found')",
  "        return vsp.SetParmValByID(pid, args['value'])",
  "    if api == 'parm_index':",
  "        return [[pid, vsp.GetParmName(pid), vsp.GetParmGroupName(pid)]",
  "                for pid in vsp.GetGeomParmIDs(args['geom_id'])]",
  "    if api == 'set_parms_by_id':",
  "        for item in args['items']:",
  "            vsp.SetParmValByID(item['parm_id'], item['value'])",
  "        return len(args['items'])",
  "    if api == 'write_work_file':",
  "        with open(args['path'], 'wb') as handle:",
  "            handle.write(base64.b64decode(args['base64']))",
  '        return args["path"]',
  '    fn = getattr(vsp, api, None)',
  "    if fn is None:",
  "        raise AttributeError('unknown API: ' + api)",
  '    names = [n for n in inspect.signature(fn).parameters if n != "self"]',
  '    kwargs = {k: v for k, v in args.items() if k in names}',
  '    if len(kwargs) == len(args):',
  '        return fn(**kwargs)',
  '    return fn(*args.values())',
  '',
  'def __bridge(api, args):',
  '    try:',
  "        return json.dumps({'ok': True, 'value': __bridge_call(api, args)}, default=str)",
  '    except Exception as error:',
  "        return json.dumps({'ok': False, 'error': str(error)})",
  '',
].join('\n')

/** Execute one API call in the page's Python session and return its value. */
export async function runBridgeCall(api: string, args: Record<string, unknown>): Promise<unknown> {
  const literal = JSON.stringify(args).replace(/'''/g, "\\'\\'\\'")
  const code = [
    PRELUDE,
    `__bridge_result = __bridge(${JSON.stringify(api)}, json.loads(r'''${literal}'''))`,
    '__bridge_result',
  ].join('\n')
  const run = await runInConsole(code)
  if (!run.ok) throw new Error(run.error ?? 'python failed')
  const match = run.value.match(/\{[\s\S]*\}/)
  if (!match) throw new Error(`unexpected bridge output: ${run.value.slice(0, 120)}`)
  const reply = JSON.parse(match[0]) as { ok: boolean; value?: unknown; error?: string }
  if (!reply.ok) throw new Error(reply.error ?? 'bridge call failed')
  return reply.value
}

/** Connect the page to the agent backend and serve its API calls until disposed. */
export function startAgentBridge(options: BridgeOptions = {}): () => void {
  const url = options.url ?? defaultSocketUrl()
  let closed = false
  let socket: WebSocket | null = null
  let retry: ReturnType<typeof setTimeout> | undefined

  let queue: Promise<void> = Promise.resolve()
  const serial = <T,>(task: () => Promise<T>): Promise<T> => {
    const next = queue.then(task, task)
    queue = next.then(() => undefined, () => undefined)
    return next
  }

  const open = () => {
    if (closed) return
    const connection = new WebSocket(url)
    socket = connection
    connection.onopen = () => {
      connection.send(JSON.stringify({ type: 'hello', session_id: getEngineSessionId(), runtime: { engine: 'webvsp' } }))
    }
    // A cancel applies only to a request queued on this exact socket. Once a
    // handler starts, this protocol never claims it stopped or made no changes.
    const queued = new Map<string, { cancelled: boolean }>()
    connection.onmessage = async (event) => {
      const receivedAt = performance.now()
      let message: { type?: string; id?: string; api?: string; expires_at_ms?: number; measure_bridge?: boolean; args?: Record<string, unknown> }
      try {
        message = JSON.parse(String(event.data))
      } catch {
        return
      }
      if (!message || typeof message !== 'object' || Array.isArray(message)) return
      if (message.type === 'welcome') options.onStatus?.(true)
      if (typeof message.id !== 'string' || !message.id) return
      if (message.type === 'cancel') {
        const request = queued.get(message.id)
        if (request) request.cancelled = true
        return
      }
      if (typeof message.api !== 'string' || !message.api || queued.has(message.id)) return
      const { api, id, expires_at_ms } = message
      // Convert the wire timestamp once; subsequent queue time uses a monotonic clock.
      const deadline = typeof expires_at_ms === 'number' && Number.isSafeInteger(expires_at_ms)
        ? performance.now() + (expires_at_ms - Date.now()) : undefined
      const request = { cancelled: false }
      queued.set(id, request)
      const measured = message.measure_bridge === true
      let startedAt: number | undefined, finishedAt: number | undefined
      const directRead = api === 'engineering_model_inspect' || api === 'engineering_geometry_inspect' || api === GEOMETRY_INSPECT_V1_ROUTE
      const native = measured && directRead ? { native_jobs: 0, native_wait_ms: 0 } : undefined
      const send = (value: Record<string, unknown>) => {
        if (connection.readyState !== WebSocket.OPEN) return
        if (measured) value.bridge_metrics = {
          browser_queue_ms: (startedAt ?? performance.now()) - receivedAt,
          ...(startedAt !== undefined ? { browser_execute_ms: (finishedAt ?? performance.now()) - startedAt } : {}),
          ...native,
        }
        connection.send(JSON.stringify(value))
      }
      const scoped = api.startsWith('agent_workspace_') || api === 'agent_operation_get_receipt' || api.startsWith('engineering_')
      try {
        const value = await serial(async () => {
          if (closed || socket !== connection || connection.readyState !== WebSocket.OPEN) throw new Error('Browser connection closed')
          if (request.cancelled || (deadline !== undefined && performance.now() >= deadline)) {
            return {
              ok: false, code: request.cancelled ? 'CANCELLED' : 'HOST_TIMEOUT', effect_state: 'no_change',
              message: request.cancelled ? 'The browser call was cancelled before execution.' : 'The browser call expired before execution.',
            }
          }
          startedAt = performance.now()
          const { __target, ...args } = message.args ?? {}
          if (!scoped) return runBridgeCall(api, args)
          const target = __target as BrowserRunTarget | undefined
          if (!target || target.session_id !== getEngineSessionId() || target.project_id !== useAgent.getState().projectId || !/^run_[a-f0-9]{16}$/.test(target.run_id)) {
            return { ok: false, code: 'WORKSPACE_MISMATCH', message: 'Run is not bound to this browser project.' }
          }
          if (api.startsWith('engineering_design_')) return runAgentDesign(api, target, args)
          if (api.startsWith('engineering_analysis_')) return runAgentAnalysis(api, target, args)
          return api.startsWith('engineering_') ? runEngineeringRead(api, target, args, native) : runAgentWorkspace(api, target, args)
        })
        finishedAt = performance.now()
        // Legacy callers expect a scalar or a transport error, not a scoped receipt.
        if (!scoped && startedAt === undefined) {
          const rejected = value as { message: string }
          send({ id, ok: false, error: rejected.message })
        } else send({ id, ok: true, value })
      } catch (error) {
        finishedAt = performance.now()
        // A thrown plain object must not reach the agent as "[object Object]".
        const message = error instanceof Error ? error.message
          : typeof error === 'string' ? error
            : (() => { try { return JSON.stringify(error) } catch { return String(error) } })()
        if (scoped) {
          const code = (error as { code?: string } | null)?.code ?? 'BROWSER_TOOL_FAILED'
          send({ id, ok: true, value: { ok: false, code, message, operation_ref: (error as { operation_ref?: string } | null)?.operation_ref } })
        } else send({ id, ok: false, error: message })
      } finally {
        queued.delete(id)
      }
    }
    connection.onclose = () => {
      if (socket !== connection) return
      socket = null
      options.onStatus?.(false)
      if (!closed) retry = setTimeout(open, 2000)
    }
    connection.onerror = () => connection.close()
  }

  open()
  return () => {
    closed = true
    if (retry) clearTimeout(retry)
    socket?.close()
  }
}

function defaultSocketUrl(): string {
  const base = new URL(agentBase(), window.location.href)
  base.protocol = base.protocol === 'https:' ? 'wss:' : 'ws:'
  return new URL('/ws/host', base).href
}
