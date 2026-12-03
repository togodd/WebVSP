import { describe, expect, it } from 'vitest'
import {
  builtinSkillTitle,
  groupMemory,
  isBuiltinSkill,
  isReservedSkillName,
  isValidSkillName,
  memoryKindLabel,
  skillStatus,
  visibleSkills,
  type Localize,
} from './resourcePanel'
import type { A3Skill } from './api3'

const l: Localize = (_chinese, english) => english
const skill = (overrides: Partial<A3Skill>): A3Skill => ({
  id: 'sk_1',
  name: 'custom-rules',
  version: '1.0.0',
  path: '/uploads/custom-rules',
  state: 'enabled',
  digest: 'abc',
  permissions: [],
  enabled: true,
  ...overrides,
})

describe('resource panel helpers', () => {
  it('maps built-in names and falls back to the internal id', () => {
    expect(builtinSkillTitle('aircraft-concept-design', l)).toBe('Aircraft concept design')
    expect(builtinSkillTitle('openvsp-native-modeling', l)).toBe('OpenVSP native modeling')
    expect(builtinSkillTitle('aero-stability-analysis', l)).toBe('Aero & stability analysis')
    expect(builtinSkillTitle('verification-and-delivery', l)).toBe('Verification & delivery')
    expect(builtinSkillTitle('team-method', l)).toBe('team-method')
  })

  it('classifies built-in and read-only skills from either API shape', () => {
    expect(isBuiltinSkill({ builtin: true })).toBe(true)
    expect(isBuiltinSkill({ source: 'builtin' })).toBe(true)
    expect(isBuiltinSkill({ shared: true })).toBe(true)
    expect(isBuiltinSkill({ builtin: false, source: 'custom' })).toBe(false)
  })

  it('filters archived rows even if an older backend returns them', () => {
    expect(visibleSkills([
      skill({ id: 'active', state: 'enabled' }),
      skill({ id: 'archived', state: 'archived' }),
    ]).map((item) => item.id)).toEqual(['active'])
  })

  it('validates kebab-case names and reserves built-in names', () => {
    expect(isValidSkillName('uav-sizing-rules')).toBe(true)
    expect(isValidSkillName('UAV-sizing')).toBe(false)
    expect(isValidSkillName('x')).toBe(false)
    expect(isValidSkillName('two words')).toBe(false)
    const skills = [skill({ name: 'openvsp-native-modeling', builtin: true })]
    expect(isReservedSkillName('openvsp-native-modeling', skills)).toBe(true)
    expect(isReservedSkillName('custom-rules', skills)).toBe(false)
  })

  it('labels enabled, revoked and untrialled states', () => {
    expect(skillStatus({ enabled: 1, state: 'enabled' }, l)).toBe('Enabled')
    expect(skillStatus({ enabled: false, state: 'revoked' }, l)).toBe('Disabled')
    expect(skillStatus({ enabled: false, state: 'installed' }, l)).toBe('Needs review')
  })

  it('groups memory and labels its kinds', () => {
    const grouped = groupMemory([
      { id: '1', text: 'a', kind: 'preference', status: 'proposed' },
      { id: '2', text: 'b', kind: 'decision', status: 'approved' },
      { id: '3', text: 'c', kind: 'fact', status: 'rejected' },
      { id: '4', text: 'd', kind: 'assumption', status: 'forgotten' },
    ])
    expect(grouped.proposed.map((item) => item.id)).toEqual(['1'])
    expect(grouped.approved.map((item) => item.id)).toEqual(['2'])
    expect(grouped.history.map((item) => item.id)).toEqual(['3', '4'])
    expect(memoryKindLabel('preference', l)).toBe('Preference')
    expect(memoryKindLabel('decision', l)).toBe('Decision')
    expect(memoryKindLabel('assumption', l)).toBe('Assumption')
    expect(memoryKindLabel('fact', l)).toBe('Fact')
  })
})
