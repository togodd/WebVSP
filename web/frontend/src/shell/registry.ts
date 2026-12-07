/**
 * Declarative Extensibility Registry for WebVSP Studio v4.1:
 * Features register Bottom Deck panels and Command Palette actions here
 * so StudioShell stays decoupled from individual feature modules.
 */
import type { ComponentType } from 'react'

export type StudioMode = 'design' | 'codesign' | 'aero'
export type DeckPanelId = 'constraints' | 'envelopes' | 'performance' | 'tree' | 'python'

export interface DeckPanelDef {
  id: DeckPanelId
  titleZh: string
  titleEn: string
  order: number
  component: ComponentType
}

export interface CommandDef {
  id: string
  groupZh: string
  groupEn: string
  titleZh: string
  titleEn: string
  shortcut?: string
  keywords?: string
  run: () => void
}

const deckPanels = new Map<DeckPanelId, DeckPanelDef>()
const commands = new Map<string, CommandDef>()
const listeners = new Set<() => void>()

let cachedDeckPanels: DeckPanelDef[] = []
let cachedCommands: CommandDef[] = []

function emit() {
  cachedDeckPanels = [...deckPanels.values()].sort((a, b) => a.order - b.order)
  cachedCommands = [...commands.values()]
  for (const fn of listeners) fn()
}

export function registerDeckPanel(def: DeckPanelDef) {
  deckPanels.set(def.id, def)
  emit()
}

export function getDeckPanels(): DeckPanelDef[] {
  return cachedDeckPanels
}

export function registerCommands(list: CommandDef[]) {
  for (const cmd of list) commands.set(cmd.id, cmd)
  emit()
  return () => {
    for (const cmd of list) commands.delete(cmd.id)
    emit()
  }
}

export function getCommands(): CommandDef[] {
  return cachedCommands
}

export function subscribeRegistry(fn: () => void) {
  listeners.add(fn)
  return () => {
    listeners.delete(fn)
  }
}
