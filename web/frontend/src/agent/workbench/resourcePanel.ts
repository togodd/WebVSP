import type { A3Skill } from './api3'

export type Localize = (chinese: string, english: string) => string

const BUILTIN_TITLES: Record<string, [string, string]> = {
  'aircraft-concept-design': ['固定翼概念设计', 'Aircraft concept design'],
  'openvsp-native-modeling': ['OpenVSP 原生建模', 'OpenVSP native modeling'],
  'aero-stability-analysis': ['气动与操稳仿真', 'Aero & stability analysis'],
  'verification-and-delivery': ['工程核验与交付', 'Verification & delivery'],
}

export function isBuiltinSkill(item: Pick<A3Skill, 'builtin' | 'source' | 'shared'>) {
  return item.builtin === true || item.source === 'builtin' || item.shared === true
}

export function visibleSkills(skills: A3Skill[]) {
  return skills.filter((item) => item.state !== 'archived')
}

export function builtinSkillTitle(name: string, l: Localize) {
  const label = BUILTIN_TITLES[name]
  return label ? l(...label) : name
}

export function isValidSkillName(name: string) {
  return name.length >= 2 && name.length <= 64 && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(name)
}

export function isReservedSkillName(name: string, skills: A3Skill[]) {
  return skills.some((item) => isBuiltinSkill(item) && item.name === name)
}

export function skillStatus(item: Pick<A3Skill, 'enabled' | 'state'>, l: Localize) {
  if (Boolean(item.enabled) && item.state !== 'revoked') return l('已启用', 'Enabled')
  if (item.state === 'revoked') return l('已停用', 'Disabled')
  return l('待校验', 'Needs review')
}

export function memoryKindLabel(kind: string, l: Localize) {
  const labels: Record<string, [string, string]> = {
    preference: ['工程偏好', 'Preference'],
    decision: ['设计决策', 'Decision'],
    assumption: ['工况假设', 'Assumption'],
    fact: ['项目事实', 'Fact'],
    rejected: ['已拒绝', 'Rejected'],
  }
  const label = labels[kind]
  return label ? l(...label) : kind
}

export interface MemoryItemLike {
  id: string
  text: string
  kind: string
  status: string
}

export function groupMemory<T extends MemoryItemLike>(items: T[]) {
  return {
    proposed: items.filter((item) => item.status === 'proposed'),
    approved: items.filter((item) => item.status === 'approved'),
    history: items.filter((item) => item.status === 'rejected' || item.status === 'forgotten'),
  }
}

export function fileName(path: string) {
  return String(path).split('/').pop() || String(path)
}
