import { afterEach, describe, expect, it, vi } from 'vitest'
import { AgentHttpError, fetchBoundedBytes, upload } from '../agent/httpClient'

vi.mock('../api/wasmEngine', () => ({ getEngineSessionId: () => 'sess-test' }))
import { agent3 } from '../agent/workbench/api3'
import { normalizeImportName } from '../api/importStaging'
import { checkedWorkspacePath, FS_ERRNO, WORKSPACE_ROOT, workspacePath } from '../api/workspacePath'
import { base64ToBytes, bytesToBase64, sha256Hex } from './crypto'
import { triggerBlobDownload, triggerBytesDownload } from './download'
import { labelText, parseSymbol } from './fltkLabel'
import { encodePacket, utf8ByteLength } from './packet'
import { asRecord, isRecord } from './records'
import { readStorage, writeStorage } from './storage'

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('canonical frontend lib & workspacePath primitives', () => {
  it('encodePacket and utf8ByteLength use UTF-8 byte lengths (fixing multi-byte UTF-16 drift)', () => {
    expect(utf8ByteLength('机翼')).toBe(6)
    expect(encodePacket(['wing', 42, ''])).toBe('3;4:wing2:420:')
    // '机翼' is 2 UTF-16 code units, 6 UTF-8 bytes
    expect(encodePacket(['机翼', 'a:b;c'])).toBe('2;6:机翼5:a:b;c')
  })

  it('sha256Hex and chunked base64 round-trip multi-chunk payloads accurately', async () => {
    expect(await sha256Hex('abc')).toBe(
      'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad',
    )
    const large = new Uint8Array(new ArrayBuffer(20_000))
    for (let i = 0; i < large.length; i++) large[i] = i & 0xff
    const b64 = bytesToBase64(large)
    const roundtripped = base64ToBytes(b64)
    expect(roundtripped.byteLength).toBe(large.byteLength)
    expect(await sha256Hex(roundtripped)).toBe(await sha256Hex(large))
  })

  it('isRecord and asRecord narrow plain objects while rejecting arrays and primitives', () => {
    expect(isRecord({ a: 1 })).toBe(true)
    expect(isRecord(null)).toBe(false)
    expect(isRecord([1, 2])).toBe(false)
    expect(asRecord({ k: 'v' })).toEqual({ k: 'v' })
    expect(asRecord('text')).toEqual({})
    expect(asRecord(['x'])).toEqual({})
  })

  it('readStorage and writeStorage support set, removal, and throwing storage', () => {
    const map = new Map<string, string>()
    vi.stubGlobal('localStorage', {
      getItem: (k: string) => map.get(k) ?? null,
      setItem: (k: string, v: string) => { map.set(k, v) },
      removeItem: (k: string) => { map.delete(k) },
    })
    writeStorage('k1', 'v1')
    expect(readStorage('k1')).toBe('v1')
    writeStorage('k1', null)
    expect(readStorage('k1')).toBeNull()

    vi.stubGlobal('localStorage', {
      getItem: () => { throw new Error('blocked') },
      setItem: () => { throw new Error('quota') },
      removeItem: () => { throw new Error('blocked') },
    })
    expect(readStorage('k1')).toBeNull()
    expect(() => writeStorage('k1', 'v2')).not.toThrow()
    expect(() => writeStorage('k1', null)).not.toThrow()
  })

  it('triggerBlobDownload and triggerBytesDownload create, click, remove, and revoke object URLs', () => {
    const createObjectURL = vi.fn(() => 'blob:mock-1')
    const revokeObjectURL = vi.fn()
    const anchor = { href: '', download: '', click: vi.fn(), remove: vi.fn() }
    const appendChild = vi.fn()
    const scheduled: Array<() => void> = []

    vi.stubGlobal('URL', { createObjectURL, revokeObjectURL })
    vi.stubGlobal('document', {
      createElement: vi.fn(() => anchor),
      body: { appendChild },
    })
    vi.stubGlobal('window', {
      setTimeout: (fn: () => void) => {
        scheduled.push(fn)
        return 1
      },
    })

    triggerBlobDownload(new Blob(['hello']), 'a.txt', 100)
    expect(anchor.href).toBe('blob:mock-1')
    expect(anchor.download).toBe('a.txt')
    expect(appendChild).toHaveBeenCalledWith(anchor)
    expect(anchor.click).toHaveBeenCalledTimes(1)
    expect(anchor.remove).toHaveBeenCalledTimes(1)
    expect(revokeObjectURL).not.toHaveBeenCalled()
    scheduled.pop()?.()
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:mock-1')

    const bytes = new Uint8Array(new ArrayBuffer(3))
    bytes.set([1, 2, 3])
    triggerBytesDownload(bytes, 'model.stp', 'application/step')
    expect(anchor.download).toBe('model.stp')
    expect(createObjectURL).toHaveBeenCalledTimes(2)
  })

  it('workspacePath and checkedWorkspacePath enforce full path and symlink security matrix', () => {
    expect(WORKSPACE_ROOT).toBe('/work')
    expect(workspacePath('uav.vsp3')).toBe('/work/uav.vsp3')
    expect(() => workspacePath('/etc/passwd')).toThrow()
    expect(() => workspacePath('/work/../secret')).toThrow()

    class MockErrno extends Error {
      errno: number
      constructor(errno: number) {
        super(`errno ${errno}`)
        this.errno = errno
      }
    }
    const modes: Record<string, number> = {
      '/work': 0o040755,
      '/work/sub': 0o040755,
      '/work/sub/uav.vsp3': 0o100644,
      '/work/link': 0o120777,
    }
    const mockFs = {
      ErrnoError: MockErrno,
      lstat(p: string) {
        if (!(p in modes)) throw new MockErrno(FS_ERRNO.ENOENT)
        return { mode: modes[p] }
      },
    }
    const expectErrno = (fn: () => unknown, errno: number) => {
      try {
        fn()
        throw new Error(`Expected errno ${errno}`)
      } catch (err) {
        expect(err).toBeInstanceOf(MockErrno)
        expect((err as MockErrno).errno).toBe(errno)
      }
    }

    expect(checkedWorkspacePath(mockFs, '/work')).toBe('/work')
    expect(checkedWorkspacePath(mockFs, '/work/sub/uav.vsp3')).toBe('/work/sub/uav.vsp3')
    expect(checkedWorkspacePath(mockFs, '/work/sub/new.vsp3', { missingLeaf: true })).toBe('/work/sub/new.vsp3')
    expect(checkedWorkspacePath(mockFs, '/work/link', { lookupLink: true })).toBe('/work/link')

    expectErrno(() => checkedWorkspacePath(mockFs, 'relative.vsp3'), FS_ERRNO.EINVAL)
    expectErrno(() => checkedWorkspacePath(mockFs, '/work/bad\\name'), FS_ERRNO.EINVAL)
    expectErrno(() => checkedWorkspacePath(mockFs, '/work/bad\0name'), FS_ERRNO.EINVAL)
    expectErrno(() => checkedWorkspacePath(mockFs, '/etc/passwd'), FS_ERRNO.EACCES)
    expectErrno(() => checkedWorkspacePath(mockFs, '/work/../etc/passwd'), FS_ERRNO.EACCES)
    expectErrno(() => checkedWorkspacePath(mockFs, '/work', { allowRoot: false }), FS_ERRNO.EACCES)
    expectErrno(() => checkedWorkspacePath(mockFs, '/work/link'), FS_ERRNO.ELOOP)
    expectErrno(() => checkedWorkspacePath(mockFs, '/work/link/file'), FS_ERRNO.ELOOP)
    expectErrno(() => checkedWorkspacePath(mockFs, '/work/sub/uav.vsp3/child'), FS_ERRNO.ENOTDIR)
    expectErrno(() => checkedWorkspacePath(mockFs, '/work/sub/missing.vsp3'), FS_ERRNO.ENOENT)
  })

  it('AgentHttpError and fetchBoundedBytes handle HTTP/2 empty statusText, empty body, and byte limits', async () => {
    expect(new AgentHttpError(404, '', 'HTTP 404').message).toBe('HTTP 404')
    expect(new AgentHttpError(500, { message: 'boom' }, 'HTTP 500').message).toBe('boom')

    vi.stubGlobal('fetch', vi.fn(async () => new Response(null, { status: 404, statusText: '' })))
    await expect(fetchBoundedBytes('/api/x', 1024)).rejects.toMatchObject({
      name: 'AgentHttpError',
      status: 404,
      message: 'HTTP 404',
    })

    vi.stubGlobal('fetch', vi.fn(async () => ({ ok: true, status: 200, statusText: 'OK', body: null }) as unknown as Response))
    await expect(fetchBoundedBytes('/api/x', 1024)).rejects.toMatchObject({
      name: 'AgentHttpError',
      status: 200,
      message: 'Empty response body (HTTP 200)',
    })

    const cancel = vi.fn(async () => { throw new Error('cancel error must not mask limit error') })
    const read = vi.fn()
      .mockResolvedValueOnce({ done: false, value: new Uint8Array([1, 2, 3, 4]) })
      .mockResolvedValueOnce({ done: false, value: new Uint8Array([5, 6, 7, 8]) })
    vi.stubGlobal('fetch', vi.fn(async () => ({
      ok: true,
      status: 200,
      statusText: 'OK',
      body: { getReader: () => ({ read, cancel }) },
    }) as unknown as Response))
    await expect(fetchBoundedBytes('/api/x', 5, undefined, 'Too big')).rejects.toThrow('Too big')
    expect(cancel).toHaveBeenCalledTimes(1)
  })

  it('upload joins query parameters cleanly without double-? and uploadSkill builds a valid URL', async () => {
    const fetchMock = vi.fn<(...args: [string, RequestInit?]) => Promise<Response>>(async () => new Response(JSON.stringify({ id: 'skill-1' }), {
      status: 200,
      headers: { 'content-type': 'application/json' },
    }))
    vi.stubGlobal('fetch', fetchMock)

    const file = new File(['# skill'], 'demo.md', { type: 'text/markdown' })
    await upload('/api/test/upload?existing=1', file, { project_id: 'p1' })
    expect(fetchMock).toHaveBeenLastCalledWith(
      expect.stringMatching(/\/api\/test\/upload\?existing=1&project_id=p1$/),
      expect.objectContaining({ method: 'POST' }),
    )

    await agent3.uploadSkill('proj-1', file, false)
    const calledUrl = String(fetchMock.mock.calls.at(-1)?.[0] ?? '')
    expect(calledUrl.split('?')).toHaveLength(2)
    const parsed = new URL(calledUrl)
    expect(parsed.pathname).toBe('/api/agent3/skills/upload')
    expect(parsed.searchParams.get('project_id')).toBe('proj-1')
    expect(parsed.searchParams.get('auto_enable')).toBe('false')
  })

  it('labelText/parseSymbol and normalizeImportName handle mnemonics, escapes, and control chars cleanly', () => {
    expect(labelText('&File')).toBe('File')
    expect(labelText('A && B')).toBe('A & B')
    expect(labelText('&&&Next')).toBe('&Next')
    expect(labelText('Trail&')).toBe('Trail&')
    expect(labelText('@@raw')).toBe('@raw')
    expect(parseSymbol('@2>>')).toMatchObject({ glyph: '\u25B6\u25B6', rotate: -270 })
    expect(labelText('@2>>')).toBe('\u25B6\u25B6')

    expect(normalizeImportName('wing_v1.vsp3')).toBe('wing_v1.vsp3')
    expect(() => normalizeImportName('bad\x00name')).toThrow(TypeError)
    expect(() => normalizeImportName('bad\x1fname')).toThrow(TypeError)
    expect(() => normalizeImportName('bad\x7fname')).toThrow(TypeError)
    expect(() => normalizeImportName('a/b')).toThrow(TypeError)
    expect(() => normalizeImportName('a:b')).toThrow(TypeError)
  })
})
