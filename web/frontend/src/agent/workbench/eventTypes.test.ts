import { readFileSync } from 'node:fs'
import { describe, it, expect } from 'vitest'
import { AGENT_EVENT_TYPES, EPHEMERAL_SSE_EVENTS } from './eventTypes'

describe('Agent event wire contract', () => {
  it('subscribes to every event that the backend can persist and replay', () => {
    const source = readFileSync(new URL('../../../../../agent/backend/app/agent3/models.py', import.meta.url), 'utf8')
    const literal = source.match(/EventType = Literal\[([\s\S]*?)\]/)![1]
    const names = [...literal.matchAll(/"([a-z_]+)"/g)].map(match => match[1])
    expect([...AGENT_EVENT_TYPES]).toEqual(names)
    expect(new Set(AGENT_EVENT_TYPES).size).toBe(AGENT_EVENT_TYPES.length)
  })
  it('keeps live draft frames outside the durable registry', () => {
    expect(EPHEMERAL_SSE_EVENTS).toEqual(['assistant_delta', 'reasoning_delta', 'stream_reset'])
    const durable = new Set<string>(AGENT_EVENT_TYPES)
    expect(EPHEMERAL_SSE_EVENTS.some(type => durable.has(type))).toBe(false)
  })
})
