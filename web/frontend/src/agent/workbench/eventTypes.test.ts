import { readFileSync } from 'node:fs'
import { describe, it, expect } from 'vitest'
import { AGENT_EVENT_TYPES } from './eventTypes'

describe('Agent event wire contract', () => {
  it('subscribes to every event that the backend can persist and replay', () => {
    const source = readFileSync(new URL('../../../../../agent/backend/app/agent3/models.py', import.meta.url), 'utf8')
    const literal = source.match(/EventType = Literal\[([\s\S]*?)\]/)![1]
    const names = [...literal.matchAll(/"([a-z_]+)"/g)].map(match => match[1])
    expect([...AGENT_EVENT_TYPES].sort()).toEqual(names.sort())
    expect(new Set(AGENT_EVENT_TYPES).size).toBe(AGENT_EVENT_TYPES.length)
  })
})
