import { dismissPartialImport, usePartialImportNotice } from './api/partialImportNotice'
import { useLocale } from './i18n'

/** This is not modal and never moves focus; application modal/shortcut handling still applies. */
export function PartialImportNotice() {
  const notices = usePartialImportNotice((state) => state.notices)
  const zh = useLocale((s) => s.locale === 'zh')
  return (
    <section
      data-partial-import-notice
      aria-label={zh ? '导入严重警告' : 'Serious import warnings'}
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
            {zh ? '导入可能只完成了一部分' : 'Import may have only partially completed'}
          </strong>
          <p style={{ margin: '6px 0' }}>
            {zh
              ? '导入过程中发生错误。内存文件或文件关联可能已改变，状态不确定，当前模型可能不会写回原文件。本页已阻止重新关联本次涉及的同名路径；请检查内容并另存为不同名称，核对原始文件。刷新会丢失页面内状态。'
              : 'An error occurred during import. In-memory files or links may have changed; their state is uncertain and the model may not be written back to the original file. This page blocks rebinding the affected exact paths. Check the contents and save under a different name; verify the original files. Reloading loses in-page state.'}
          </p>
          <p style={{ margin: '6px 0', color: 'var(--s-fg-2)' }}>
            {zh
              ? '相同警告会合并显示；关闭会确认已显示的同类警告。'
              : 'Identical warnings are merged; dismissing acknowledges the warnings displayed together.'}
          </p>
          <button
            type="button"
            className="ds-btn soft-danger sm"
            onClick={() => dismissPartialImport(id)}
          >
            {zh ? '关闭警告' : 'Dismiss warning'}
          </button>
        </div>
      ))}
    </section>
  )
}
