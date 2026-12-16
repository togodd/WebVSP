import { useT } from './i18n'

export function IsolationWarningBanner() {
  const t = useT()
  const origin = typeof window !== 'undefined' ? window.location.origin : ''
  return (
    <div
      role="alert"
      data-testid="coi-warning-banner"
      style={{
        position: 'fixed',
        top: 0,
        left: 0,
        right: 0,
        zIndex: 9999,
        padding: '8px 14px',
        background: '#7c2d12',
        color: '#fef3c7',
        fontSize: '12px',
        lineHeight: 1.5,
        borderBottom: '1px solid #f59e0b',
      }}
    >
      {t('coi.warning', { origin })}
    </div>
  )
}
