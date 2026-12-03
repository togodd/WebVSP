import { describe, expect, it } from 'vitest'
import type { A3Event } from './api3'
import { AgentHttpError } from '../httpClient'
import { recoveryFromParts, recoveryFromRequest } from './recovery'
import type { ReplyPart } from './transcript'

const result = (data: Record<string, unknown>, ok = true): ReplyPart => ({
  kind: 'tool',
  call: { seq: 1, type: 'tool_call', payload: { tool: 'vsp_analyze' }, run_id: 'r', thread_id: 't', created_at: '' } as A3Event,
  result: { seq: 2, type: 'tool_result', payload: { tool: 'vsp_analyze', ok, data }, run_id: 'r', thread_id: 't', created_at: '' } as A3Event,
})
const en = (_cn: string, english: string) => english
const zh = (chinese: string) => chinese
const failure = (payload: Record<string, unknown>, type = 'error'): ReplyPart => ({
  kind: 'event', event: { thread_id: 't', seq: 1, type, payload, run_id: 'r', created_at: '' },
})

describe('workbench recovery state', () => {
  it('turns a native convergence hint into a VLM recovery prompt', () => {
    expect(recoveryFromParts([result({ digest: { convergence_hint: {
      status: 'unconverged', actions: ['Increase wake iterations'],
    } } })], en)).toMatchObject({ action: 'vlm', title: 'Standard convergence not reached' })
  })

  it('keeps a failed tool visible as a retryable state', () => {
    expect(recoveryFromParts([result({}, false)], zh)).toMatchObject({ action: 'retry', title: '工程工具执行失败' })
  })

  it.each([
    ['HOST_OFFLINE', 'reconnect', '浏览器引擎已断开'],
    ['STALE_MODEL', 'retry', '需要重新读取模型'],
    ['FROZEN_SNAPSHOT', 'retry', '需要重新读取模型'],
    ['TASK_BUDGET', 'standard', '本轮任务预算已用完'],
    ['TOOL_BUDGET', 'standard', '本轮任务预算已用完'],
    ['PROVIDER_TIMEOUT', 'provider', '无法连接模型服务'],
    ['PROVIDER_CONNECTION_FAILED', 'provider', '无法连接模型服务'],
    ['WASM_OOM', 'retry', '浏览器求解内存不足'],
  ])('maps %s to the requested action in both languages', (code, action, title) => {
    const part = failure({ code }, 'task_suspended')
    expect(recoveryFromParts([part], zh)).toMatchObject({ title, action })
    expect(recoveryFromParts([part], en)).toMatchObject({ action })
    expect(recoveryFromParts([part], en)?.title).not.toBe(title)
  })

  it('distinguishes upstream payment/rate status from the outer HTTP status', () => {
    expect(recoveryFromRequest(new AgentHttpError(502, { provider_http_status: 402 }, ''), en))
      .toMatchObject({ action: 'provider', title: 'Model account requires payment' })
    expect(recoveryFromRequest(new AgentHttpError(429, 'quota', ''), en))
      .toMatchObject({ action: 'provider', title: 'Model rate limit reached' })
    expect(recoveryFromParts([failure({ message: 'TLS handshake timeout' })], en))
      .toMatchObject({ action: 'provider' })
  })

  it('recognizes a stopped task in a failed tool result and the terminal event', () => {
    expect(recoveryFromParts([result({ code: 'TASK_NOT_ACTIVE' }, false)], zh))
      .toMatchObject({ action: 'retry', title: '任务状态已停止' })
    expect(recoveryFromParts([failure({ code: 'TASK_NOT_ACTIVE' })], en))
      .toMatchObject({ action: 'retry', title: 'Task is no longer active' })
  })

  it('offers receipts for uncertain writes and never turns cancellation into a retry', () => {
    expect(recoveryFromParts([result({ effect_state: 'unknown', code: 'HOST_OFFLINE' }, false)], en))
      .toMatchObject({ action: 'activity' })
    expect(recoveryFromParts([result({ code: 'CANCELLED' }, false)], en)).toBeUndefined()
  })
})
