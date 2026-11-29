import { afterEach, describe, it, expect, vi } from 'vitest'
import { request, upload, AgentHttpError } from './httpClient'

afterEach(() => vi.unstubAllGlobals())

describe('Agent HTTP transport', () => {
  it('retains custom headers and parses structured errors', async () => {
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: { message: 'scope changed', code: 'SCOPE' } }), { status: 409 }))
    vi.stubGlobal('fetch', fetch)
    const failed = request('/api/test', { headers: new Headers({ 'x-test': 'yes' }) })
    await expect(failed).rejects.toMatchObject({ status: 409, message: 'scope changed', detail: { code: 'SCOPE' } })
    expect(fetch.mock.calls[0][1].headers.get('x-test')).toBe('yes')
  })

  it('lets fetch generate the multipart boundary', async () => {
    const fetch = vi.fn().mockResolvedValue(new Response('{}'))
    vi.stubGlobal('fetch', fetch)
    await upload('/api/upload', new File(['x'], 'data.txt'), { project_id: 'a b' })
    expect(fetch.mock.calls[0][0]).toContain('project_id=a+b')
    expect(fetch.mock.calls[0][1].headers.has('content-type')).toBe(false)
    expect(fetch.mock.calls[0][1].body.get('file').name).toBe('data.txt')
  })

  it('preserves a non-JSON error status', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('unavailable', { status: 503, statusText: 'Unavailable' })))
    const failed = request('/api/test')
    await expect(failed).rejects.toBeInstanceOf(AgentHttpError)
    await expect(failed).rejects.toMatchObject({ status: 503, message: 'Unavailable' })
  })
})
