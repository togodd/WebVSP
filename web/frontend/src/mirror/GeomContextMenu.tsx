import { useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { useT } from '../i18n'
import { dispatchGeomAction, geomActionWidget, type GeomAction, type GeomTarget, type NativeGeomAction } from './geomBrowserActions'

export interface GeomMenuAnchor {
  x: number
  y: number
  title: string
  target?: GeomTarget
  origin: HTMLElement
}

type Group = 'main' | 'visibility' | 'order'
const orderActions = ['up', 'down', 'top', 'bottom', 'promote', 'demote'] as const
const visibilityActions = ['show', 'hide', 'only'] as const
const apple = () => /Mac|iPhone|iPad/i.test(navigator.platform)
export const geomShortcut = () => {
  const mod = apple() ? '⌘' : 'Ctrl+'
  return { copy: `${mod}C`, cut: `${mod}X`, paste: `${mod}V`, all: `${mod}A`, delete: 'Delete / X', rename: 'F2', duplicate: 'Shift+D', hide: 'H', only: 'Shift+H', showAll: 'Alt+H' } as Partial<Record<GeomAction, string>>
}

export function GeomContextMenu({ anchor, close }: { anchor: GeomMenuAnchor; close: (restoreFocus?: boolean) => void }) {
  const t = useT()
  const ref = useRef<HTMLDivElement>(null)
  const [group, setGroup] = useState<Group>('main')
  const fromGroup = useRef('')
  const nativeEnabled = (action: NativeGeomAction) => geomActionWidget(action)?.act === true
  const one = anchor.target?.ids.length === 1
  const shortcuts = geomShortcut()
  useLayoutEffect(() => {
    const el = ref.current!
    const place = () => {
      const box = el.getBoundingClientRect()
      el.style.left = `${Math.max(6, Math.min(anchor.x, window.innerWidth - box.width - 6))}px`
      el.style.top = `${Math.max(6, Math.min(anchor.y, window.innerHeight - box.height - 6))}px`
    }
    place()
    const previous = group === 'main' && fromGroup.current ? el.querySelector<HTMLButtonElement>(`[data-group="${fromGroup.current}"]`) : null
    ;(previous ?? el.querySelector<HTMLButtonElement>('[role=menuitem]:not(:disabled)'))?.focus({ preventScroll: true })
    const outside = (e: PointerEvent) => { if (!el.contains(e.target as Node)) close(false) }
    window.addEventListener('pointerdown', outside)
    window.addEventListener('resize', place)
    return () => {
      window.removeEventListener('pointerdown', outside)
      window.removeEventListener('resize', place)
    }
  }, [anchor, close, group])

  const item = (action: GeomAction, enabled = true) => (
    <button key={action} type="button" role="menuitem" tabIndex={-1} disabled={!enabled}
      className={action === 'delete' ? 'geom-menu-danger' : undefined}
      onClick={() => {
        close()
        dispatchGeomAction(action, anchor.target)
      }}>
      <span>{t(`geomBrowser.${action}`)}</span>
      {shortcuts[action] && <kbd>{shortcuts[action]}</kbd>}
    </button>
  )
  const subsection = (key: Exclude<Group, 'main'>) => (
    <button type="button" role="menuitem" tabIndex={-1} data-group={key} onClick={() => { fromGroup.current = key; setGroup(key) }}>
      <span>{t(`geomBrowser.${key}`)}</span><span aria-hidden="true">›</span>
    </button>
  )
  return createPortal(
    <div ref={ref} className="geom-context-menu" role="menu" aria-label={anchor.title}
      data-geom-menu onContextMenu={e => e.preventDefault()}
      onKeyDown={e => {
        e.stopPropagation()
        if (e.key === 'Tab') { close(); return }
        if (e.key === 'Escape' || e.key === 'ArrowLeft') {
          e.preventDefault()
          if (group !== 'main') setGroup('main')
          else close()
          return
        }
        const focused = e.target as HTMLButtonElement
        if (e.key === 'ArrowRight' && focused.dataset.group) {
          e.preventDefault()
          focused.click()
        }
        if (!['ArrowUp', 'ArrowDown', 'Home', 'End'].includes(e.key)) return
        e.preventDefault()
        const items = Array.from(ref.current!.querySelectorAll<HTMLButtonElement>('[role=menuitem]:not(:disabled)'))
        const n = items.indexOf(focused)
        const index = e.key === 'Home' ? 0 : e.key === 'End' ? items.length - 1 : (n + (e.key === 'ArrowUp' ? -1 : 1) + items.length) % items.length
        items[index]?.focus()
      }}>
      <div className="geom-menu-title" title={anchor.title}>{anchor.title}</div>
      {group !== 'main' ? <>
        <button type="button" role="menuitem" tabIndex={-1} onClick={() => setGroup('main')}>‹ {t('geomBrowser.back')}</button>
        <hr role="separator" />
        {(group === 'order' ? orderActions : visibilityActions).map(action => item(action, nativeEnabled(action) && (group !== 'order' || one)))}
      </> : anchor.target ? <>
        {item('rename', one)}
        <hr role="separator" />
        {item('copy', nativeEnabled('copy'))}{item('cut', nativeEnabled('cut'))}{item('paste', one && nativeEnabled('paste'))}
        {item('duplicate')}{item('clone', nativeEnabled('clone'))}
        <hr role="separator" />
        {subsection('visibility')}{one && subsection('order')}
        <hr role="separator" />
        {item('delete', nativeEnabled('delete'))}
      </> : <>
        {item('all', nativeEnabled('all'))}{item('pasteRoot', nativeEnabled('paste'))}{item('showAll', nativeEnabled('show'))}
      </>}
    </div>, document.body,
  )
}
