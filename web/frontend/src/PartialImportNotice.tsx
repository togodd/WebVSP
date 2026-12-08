import { dismissPartialImport, usePartialImportNotice } from './api/partialImportNotice'
import { useT } from './i18n'

/** This is not modal and never moves focus; application modal/shortcut handling still applies. */
export function PartialImportNotice() {
  const notices = usePartialImportNotice((state) => state.notices)
  const t = useT()
  return (
    <section
      data-partial-import-notice
      aria-label={t('notice.partialImportAria')}
      style={{
        position: 'fixed',
        left: 16,
        bottom: 16,
        zIndex: 'var(--s-z-modal)',
        maxWidth: 'min(460px, 90vw)',
        maxHeight: '50vh',
        overflow: 'auto',
      }}
    >
      {notices.map((id) => (
        <div
          key={id}
          role="alert"
          style={{
            background: 'var(--s-bg-2)',
            color: 'var(--s-fg-0)',
            border: '1px solid var(--s-err-border)',
            borderRadius: 'var(--s-radius-lg)',
            boxShadow: 'var(--s-shadow-pop)',
            padding: '12px 14px',
            marginTop: 8,
            fontSize: 'var(--text-sm)',
            lineHeight: 1.5,
          }}
        >
          <strong style={{ color: 'var(--s-err)' }}>
            {t('notice.partialImportTitle')}
          </strong>
          <p style={{ margin: '6px 0' }}>
            {t('notice.partialImportBody')}
          </p>
          <p style={{ margin: '6px 0', color: 'var(--s-fg-2)' }}>
            {t('notice.partialImportMerged')}
          </p>
          <button
            type="button"
            className="ds-btn soft-danger sm"
            onClick={() => dismissPartialImport(id)}
          >
            {t('notice.partialImportDismiss')}
          </button>
        </div>
      ))}
    </section>
  )
}
