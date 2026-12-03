import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { reconnectAgentBridge, startAgentBridge } from './bridge'
import { IsolatedEnginePool } from './isolated/pool'

const mocks = vi.hoisted(() => ({ read: vi.fn(), workspace: vi.fn(), design: vi.fn() }))
vi.mock('./engineeringBridge', () => ({ runEngineeringRead: mocks.read }))
vi.mock('./workspaceBridge', () => ({ runAgentWorkspace: mocks.workspace }))
vi.mock('./analysisBridge', () => ({ runAgentAnalysis: vi.fn() }))
vi.mock('./designBridge', () => ({ runAgentDesign: mocks.design }))
vi.mock('../python/pythonConsole', () => ({ runInConsole: vi.fn() }))
vi.mock('../api/wasmEngine', () => ({ getEngineSessionId: () => 'session' }))
vi.mock('./store', () => ({ useAgent: { getState: () => ({ projectId: 'project' }) } }))
vi.mock('./api', () => ({ agentBase: () => '' }))

class Socket {
  static OPEN = 1
  static opened: Socket[] = []
  readyState = Socket.OPEN
  onopen?: () => void
  onclose?: () => void
  onmessage?: (event: { data: string }) => Promise<void>
  replies: Record<string, unknown>[] = []
  constructor() { Socket.opened.push(this) }
  send(data: string) { this.replies.push(JSON.parse(data)) }
  close() { this.readyState = 3; this.onclose?.() }
  receive(data: unknown) { return this.onmessage?.({ data: JSON.stringify(data) }) }
}

const args = { __target: { session_id: 'session', project_id: 'project', run_id: 'run_1234567890abcdef' } }
let dispose: () => void
let socket: Socket
function holdRead() {
  let finish!: (value: object) => void
  mocks.read.mockImplementationOnce(() => new Promise(resolve => { finish = resolve }))
  const reply = socket.receive({ id: 'read', api: 'engineering_model_inspect', args })
  return { end: () => finish({ read: true }), reply }
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'Date', 'performance'] })
  vi.stubGlobal('WebSocket', Socket)
  Socket.opened = []
  mocks.read.mockReset().mockResolvedValue({ read: true })
  mocks.workspace.mockReset().mockResolvedValue({ effect_state: 'committed' })
  mocks.design.mockReset()
  dispose = startAgentBridge({ url: 'ws://localhost/unused' })
  socket = Socket.opened[0]
})
afterEach(() => { dispose(); vi.useRealTimers(); vi.unstubAllGlobals() })

describe('Agent bridge request lifecycle', () => {
  it('reconnects a closed socket immediately without duplicating an already open bridge', async () => {
    reconnectAgentBridge()
    expect(Socket.opened).toHaveLength(1)
    socket.close()
    reconnectAgentBridge()
    expect(Socket.opened).toHaveLength(2)
    await vi.advanceTimersByTimeAsync(2000)
    expect(Socket.opened).toHaveLength(2)
  })
  it('aborts the active native worker and VSPAERO child synchronously on a socket cancellation', async () => {
    const alive = new Set<object>()
    const create = () => {
      const worker = { onmessage: undefined as ((event: { data: unknown }) => void) | undefined,
        terminate: vi.fn(() => alive.delete(worker)), postMessage: vi.fn() }
      alive.add(worker)
      return worker
    }
    const owner = create(), child = create()
    const pool = new IsolatedEnginePool(() => owner as unknown as Worker, 1000, () => child as unknown as Worker)
    mocks.design.mockImplementationOnce((_api, _target, _args, signal) =>
      pool.run({ kind: 'blank', bytes: new Uint8Array(), name: '', assets: 'http://localhost/' }, 10000, signal))
    const reply = socket.receive({ id: 'solve', api: 'engineering_design_native_analysis', args })
    await Promise.resolve()
    owner.onmessage?.({ data: { channel: 'child', type: 'open', id: 1, kind: 'program' } })
    expect(alive.size).toBe(2)
    const cancel = socket.receive({ type: 'cancel', id: 'solve' })
    expect(alive.size).toBe(0)
    await Promise.all([cancel, reply])
    expect(socket.replies).toMatchObject([{ id: 'solve', ok: true, value: { code: 'CANCELLED', effect_state: 'no_change' } }])
    pool.dispose()
  })
  it('passes the verified scope and collects native measurements for the atomic geometry route', async () => {
    const api = 'engineering_geometry_inspect_v1'
    const request = { model_ref: 'model', geometry_id: 'wing', include: ['sections'], project_id: 'ignored' }
    mocks.read.mockImplementationOnce((_api, _target, _args, measurement) => {
      measurement.native_jobs++
      measurement.native_wait_ms += 42
      return { read: true }
    })
    await socket.receive({ id: 'inspect', api, args: { ...args, ...request }, measure_bridge: true })
    expect(mocks.read).toHaveBeenCalledExactlyOnceWith(api, args.__target, request, { native_jobs: 1, native_wait_ms: 42 })
    expect(socket.replies).toMatchObject([{ id: 'inspect', ok: true, value: { read: true },
      bridge_metrics: { native_jobs: 1, native_wait_ms: 42 } }])
  })

  it('does not start an expired queued write and does not report execution metrics', async () => {
    const blocker = holdRead()
    await Promise.resolve()
    const reply = socket.receive({ id: 'write', api: 'agent_workspace_write_bytes', args,
      expires_at_ms: Date.now() + 100, measure_bridge: true })
    await vi.advanceTimersByTimeAsync(110)
    blocker.end()
    await Promise.all([blocker.reply, reply])
    expect(mocks.workspace).not.toHaveBeenCalled()
    expect(socket.replies.find(item => item.id === 'write')).toMatchObject({ ok: true,
      value: { ok: false, code: 'HOST_TIMEOUT', effect_state: 'no_change' },
      bridge_metrics: { browser_queue_ms: 110 },
    })
    expect(socket.replies.find(item => item.id === 'write')?.bridge_metrics).not.toHaveProperty('browser_execute_ms')
  })

  it('cancels a queued request, but returns the genuine reply once a handler has started', async () => {
    const blocker = holdRead()
    await Promise.resolve()
    const reply = socket.receive({ id: 'write', api: 'agent_workspace_write_bytes', args })
    await socket.receive({ type: 'cancel', id: 'write' })
    await socket.receive({ type: 'cancel', id: 'read' })
    blocker.end()
    await Promise.all([blocker.reply, reply])
    expect(mocks.workspace).not.toHaveBeenCalled()
    expect(socket.replies).toContainEqual({ id: 'read', ok: true, value: { read: true } })
    expect(socket.replies.find(item => item.id === 'write')).toMatchObject({ ok: true,
      value: { ok: false, code: 'CANCELLED', effect_state: 'no_change' },
    })
  })

  it('does not replay old-socket writes after reconnect and accepts a fresh request', async () => {
    const blocker = holdRead()
    await Promise.resolve()
    const old = socket.receive({ id: 'same', api: 'agent_workspace_write_bytes', args })
    socket.close()
    await vi.advanceTimersByTimeAsync(2000)
    const replacement = Socket.opened[1]
    const fresh = replacement.receive({ id: 'same', api: 'agent_workspace_write_bytes', args })
    await socket.receive({ type: 'cancel', id: 'same' })
    blocker.end()
    await Promise.all([blocker.reply, old, fresh])
    expect(mocks.workspace).toHaveBeenCalledOnce()
    expect(socket.replies).toEqual([])
    expect(replacement.replies).toEqual([{ id: 'same', ok: true, value: { effect_state: 'committed' } }])
  })

  it('does not treat an expired unscoped legacy request as a successful scalar', async () => {
    await socket.receive({ id: 'legacy', api: 'query_params', expires_at_ms: Date.now() - 1 })
    expect(socket.replies).toEqual([{ id: 'legacy', ok: false, error: 'The browser call expired before execution.' }])
  })

  it('executes the same in-flight ID only once and keeps requests without a deadline working', async () => {
    const first = socket.receive({ id: 'write', api: 'agent_workspace_write_bytes', args })
    const duplicate = socket.receive({ id: 'write', api: 'agent_workspace_write_bytes', args })
    await Promise.all([first, duplicate])
    expect(mocks.workspace).toHaveBeenCalledOnce()
    expect(socket.replies).toEqual([{ id: 'write', ok: true, value: { effect_state: 'committed' } }])
  })
})
