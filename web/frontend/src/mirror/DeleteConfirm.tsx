import { useEffect } from 'react'
import { create } from 'zustand'
import { t } from '../i18n'
import { useStore } from '../store'

/** X / Delete: the geoms waiting on "are you sure", and what deleting them does. */
const useDeleteAsk = create<{ names: string[]; onDelete: (() => void) | null }>(() => ({ names: [], onDelete: null }))

/** Asks before deleting the selection; onDelete runs if the answer is yes. */
export function askDelete(onDelete: () => void, names?: string[]) {
  const { tree, geomsById } = useStore.getState()
  const targets = names ?? tree?.active.map((id) => geomsById[id]?.name ?? id) ?? []
  if (targets.length) useDeleteAsk.setState({ names: targets, onDelete })
}

const close = () => useDeleteAsk.setState({ names: [], onDelete: null })

/** The prompt: Enter or Delete deletes, Esc or Cancel keeps them. No other key gets through. */
export function DeleteConfirm() {
  const { names, onDelete } = useDeleteAsk()
  const open = !!onDelete
  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      // A focused notice is outside this modal: never turn its Enter into a delete.
      if (e.target instanceof Element && e.target.closest('[data-partial-import-notice]')) {
        e.preventDefault()
        e.stopImmediatePropagation()
        return
      }
      e.stopPropagation()
      if (e.key === 'Escape') {
        e.preventDefault()
        close()
      } else if ((e.key === 'Enter' || e.key === 'Delete') && !(e.target instanceof HTMLButtonElement && e.target.dataset.cancel)) {
        e.preventDefault()
        onDelete?.()
        close()
      }
    }
    window.addEventListener('keydown', onKey, true)
    return () => window.removeEventListener('keydown', onKey, true)
  }, [open, onDelete])
  if (!open) return null
  const what = names.length === 1 ? t('delete.whatOne', { name: names[0] }) : t('delete.whatMany', { count: names.length })
  return (
    <div className="modal-backdrop" onPointerDown={(e) => e.target === e.currentTarget && close()}>
      <div className="modal prompt" role="alertdialog" aria-label={t('delete.title')}>
        <div className="modal-head">{t('delete.title')}</div>
        <div className="prompt-msg">
          {t('delete.prompt', { what })}
          {names.length > 1 && <div className="prompt-list">{names.join(', ')}</div>}
        </div>
        <div className="modal-foot">
          <span style={{ flex: 1 }} />
          <button data-cancel="1" onClick={close}>
            {t('delete.cancel')}
          </button>
          <button
            className="danger"
            autoFocus
            onClick={() => {
              onDelete?.()
              close()
            }}
          >
            {t('delete.confirm')}
          </button>
        </div>
      </div>
    </div>
  )
}
