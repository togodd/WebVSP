import { useFileNotice } from './api/fileNotice'
import { useT } from './i18n'

/** Non-interactive live region: does not take focus or intercept modal/keyboard input. */
export function FileErrorNotice() {
  const notice = useFileNotice((s) => s.notice)
  const t = useT()
  const operation = notice?.operation === 'save' ? t('notice.opSave') : t('notice.opOpen')
  const message =
    notice &&
    (notice.kind === 'busy'
      ? t('notice.fileBusy', { operation })
      : notice.kind === 'quarantine'
        ? t('notice.fileQuarantine', { operation })
        : notice.kind === 'capacity'
          ? t('notice.fileCapacity', { operation })
          : t('notice.fileFailed', { operation }))
  return (
    <div
      role="status"
      aria-live="polite"
      aria-atomic="true"
      style={{
        position: 'fixed',
        bottom: 16,
        right: 16,
        maxWidth: 'min(420px, 90vw)',
        zIndex: 'var(--s-z-modal)',
        pointerEvents: 'none',
      }}
    >
      {notice && (
        <div
          style={{
            background: 'var(--s-bg-2)',
            color: 'var(--s-fg-0)',
            border: '1px solid var(--s-sel-border)',
            borderRadius: 'var(--s-radius-lg)',
            boxShadow: 'var(--s-shadow-pop)',
            padding: '12px 14px',
            fontSize: 'var(--text-sm)',
            lineHeight: 1.5,
            overflowWrap: 'anywhere',
          }}
        >
          {message}
          {notice.name && (
            <div style={{ marginTop: 4, fontFamily: 'var(--s-mono)', fontSize: 'var(--s-text-meta)', color: 'var(--s-fg-2)' }}>
              {notice.name}
            </div>
          )}
        </div>
      )}
    </div>
  )
}
