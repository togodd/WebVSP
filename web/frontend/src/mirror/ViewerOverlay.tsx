import type { ReactNode } from 'react'
import { t } from '../i18n'

export function ViewerOverlay({ fullscreen, onToggle }: { fullscreen: boolean; onToggle: () => void }): ReactNode {
  return (
    <button
      className="status-panel-toggle"
      title={fullscreen ? t('view.showPanels') : t('view.hidePanels')}
      aria-label={fullscreen ? t('view.showPanels') : t('view.hidePanels')}
      aria-pressed={fullscreen}
      onClick={onToggle}
    >
      {fullscreen ? (
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
          <path d="M6 1.5V6H1.5M10 1.5V6h4.5M6 14.5V10H1.5M10 14.5V10h4.5" />
        </svg>
      ) : (
        <svg width="16" height="16" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5">
          <path d="M1.5 6V1.5H6M14.5 6V1.5H10M1.5 10v4.5H6M14.5 10v4.5H10" />
        </svg>
      )}
    </button>
  )
}
