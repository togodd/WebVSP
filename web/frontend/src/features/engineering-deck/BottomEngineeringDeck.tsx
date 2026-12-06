/**
 * Bottom Collapsible Engineering Deck:
 * - Collapsed by default into a calm 28px whisper bar so 70%+ of the screen stays pure 3D CAD canvas.
 * - Consumes declaratively registered panels from shell/registry.ts.
 */
import { useSyncExternalStore } from 'react'
import { Button, DragResizer } from '../../design-system/primitives'
import type { StudioSnapshot } from '../../domain/projection/selectStudioState'
import { useLocale } from '../../i18n'
import { DEFAULT_DECK_H, useLayoutStore } from '../../shell/layoutStore'
import { getDeckPanels, subscribeRegistry } from '../../shell/registry'
import './deck.css'

export function BottomEngineeringDeck({ snapshot }: { snapshot: StudioSnapshot }) {
  const zh = useLocale((s) => s.locale === 'zh')
  const deckOpen = useLayoutStore((s) => s.deckOpen)
  const deckHeight = useLayoutStore((s) => s.deckHeight)
  const activeDeckTab = useLayoutStore((s) => s.activeDeckTab)
  const setDeckOpen = useLayoutStore((s) => s.setDeckOpen)
  const setActiveDeckTab = useLayoutStore((s) => s.setActiveDeckTab)
  const setDeckHeight = useLayoutStore((s) => s.setDeckHeight)

  const panels = useSyncExternalStore(subscribeRegistry, getDeckPanels, getDeckPanels)
  const activePanel = panels.find((p) => p.id === activeDeckTab) ?? panels[0]
  const ActiveComp = activePanel?.component

  return (
    <section
      className="eng-deck"
      data-testid="bottom-engineering-deck"
      data-open={deckOpen ? '1' : '0'}
      aria-label={zh ? '底部工程面板' : 'Engineering deck'}
    >
      {deckOpen && (
        <DragResizer
          orientation="horizontal"
          ariaLabel={zh ? '调整底部工程面板高度' : 'Resize engineering deck'}
          onDelta={(dy) => setDeckHeight(useLayoutStore.getState().deckHeight - dy)}
          onReset={() => setDeckHeight(DEFAULT_DECK_H)}
        />
      )}

      <div className="eng-deck-bar">
        <div className="eng-deck-tabs" role="tablist">
          {panels.map((p) => {
            const isActive = deckOpen && activePanel?.id === p.id
            return (
              <button
                key={p.id}
                type="button"
                role="tab"
                aria-selected={isActive}
                className={`eng-deck-tab${isActive ? ' is-active' : ''}`}
                data-testid={p.id === 'python' ? 'console-open' : `deck-tab-${p.id}`}
                onClick={() => {
                  if (isActive) setDeckOpen(false)
                  else setActiveDeckTab(p.id)
                }}
              >
                {zh ? p.titleZh : p.titleEn}
              </button>
            )
          })}
        </div>

        <div className="eng-deck-meta">
          <span>{snapshot.topbarConstraintPill.text}</span>
          <Button
            variant="ghost"
            size="xs"
            iconOnly
            title={deckOpen ? (zh ? '收起底部面板' : 'Collapse deck') : zh ? '展开底部面板' : 'Expand deck'}
            onClick={() => setDeckOpen(!deckOpen)}
            data-testid="deck-toggle-btn"
          >
            {deckOpen ? '▾' : '▴'}
          </Button>
        </div>
      </div>

      {deckOpen && ActiveComp && (
        <div className="eng-deck-body" style={{ height: deckHeight }}>
          <ActiveComp />
        </div>
      )}
    </section>
  )
}
