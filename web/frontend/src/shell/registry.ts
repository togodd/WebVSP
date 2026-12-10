/**
 * Declarative Extensibility Registry for WebVSP Studio:
 * Features register Bottom Deck panels here so StudioShell stays decoupled.
 */
import type { ComponentType } from 'react'
import type { I18nKey } from '../i18n'

export type StudioMode = 'design' | 'codesign' | 'aero'
export type DeckPanelId = 'aero' | 'python'

export interface DeckPanelDef {
  id: DeckPanelId
  titleKey: I18nKey
  order: number
  component: ComponentType
}

const deckPanels = new Map<DeckPanelId, DeckPanelDef>()
const listeners = new Set<() => void>()

let cachedDeckPanels: DeckPanelDef[] = []

function emit() {
  cachedDeckPanels = [...deckPanels.values()].sort((a, b) => a.order - b.order)
  for (const fn of listeners) fn()
}

export function registerDeckPanel(def: DeckPanelDef) {
  deckPanels.set(def.id, def)
  emit()
}

export function getDeckPanels(): DeckPanelDef[] {
  return cachedDeckPanels
}

export function subscribeRegistry(fn: () => void) {
  listeners.add(fn)
  return () => {
    listeners.delete(fn)
  }
}
