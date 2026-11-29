import {
  useEffect,
  useLayoutEffect,
  useRef,
  type Dispatch,
  type SetStateAction,
  type KeyboardEvent as ReactKeyboardEvent,
} from 'react'
import { Icon, type MenuIconName } from './icons'
import type { WorkspaceFile } from '../api/workspaceFiles'
import type { useWorkspaceText } from './i18n'
export type WorkspaceMenu = { x: number; y: number; paths: string[] }
/** One entry in the context menu; `null` is a separator. */
export type MenuItem = {
  id: string
  label: string
  hint?: string
  icon?: MenuIconName
  disabled?: boolean
  danger?: boolean
  run: () => void
} | null

export function ContextMenu({
  menu,
  setMenu,
  menuFiles,
  items,
  t,
  restoreFocus,
}: {
  menu: WorkspaceMenu
  setMenu: Dispatch<SetStateAction<WorkspaceMenu | null>>
  menuFiles: WorkspaceFile[]
  items: MenuItem[]
  t: ReturnType<typeof useWorkspaceText>
  restoreFocus: () => void
}) {
  const menuRef = useRef<HTMLDivElement>(null)
  useEffect(() => {
    if (!menu) return
    const dismiss = () => setMenu(null)
    window.addEventListener('pointerdown', dismiss)
    window.addEventListener('blur', dismiss)
    return () => {
      window.removeEventListener('pointerdown', dismiss)
      window.removeEventListener('blur', dismiss)
    }
  }, [menu])

  // Keep the menu inside the window, and give it the keyboard when it opens.
  useLayoutEffect(() => {
    const el = menuRef.current
    if (!el || !menu) return
    const box = el.getBoundingClientRect()
    const x = Math.min(menu.x, window.innerWidth - box.width - 6)
    const y = Math.min(menu.y, window.innerHeight - box.height - 6)
    if (x !== menu.x || y !== menu.y) setMenu({ ...menu, x: Math.max(6, x), y: Math.max(6, y) })
  }, [menu])
  useEffect(() => {
    if (!menu) return
    const first = menuRef.current?.querySelector<HTMLButtonElement>('button:not(:disabled)')
    first?.focus()
  }, [menu])

  const runMenuItem = (item: Exclude<MenuItem, null>) => {
    setMenu(null)
    item.run()
  }
  const onMenuKeyDown = (e: ReactKeyboardEvent) => {
    const items = [
      ...(menuRef.current?.querySelectorAll<HTMLButtonElement>('button:not(:disabled)') ?? []),
    ]
    const index = items.indexOf(document.activeElement as HTMLButtonElement)
    if (e.key === 'Escape') {
      e.preventDefault()
      setMenu(null)
      restoreFocus()
      return
    }
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      items[(index + 1) % items.length]?.focus()
      return
    }
    if (e.key === 'ArrowUp') {
      e.preventDefault()
      items[(index - 1 + items.length) % items.length]?.focus()
      return
    }
    if (e.key === 'Home') {
      e.preventDefault()
      items[0]?.focus()
      return
    }
    if (e.key === 'End') {
      e.preventDefault()
      items[items.length - 1]?.focus()
      return
    }
  }

  return (
    <div
      className="ws-menu"
      ref={menuRef}
      style={{ left: menu.x, top: menu.y }}
      role="menu"
      aria-label={
        menuFiles.length > 1
          ? t('filesSelected', { count: menuFiles.length })
          : (menuFiles[0]?.rel ?? t('title'))
      }
      onPointerDown={(e) => e.stopPropagation()}
      onKeyDown={onMenuKeyDown}
    >
      {menuFiles.length > 0 && (
        <div className="ws-menu-title">
          {menuFiles.length > 1
            ? t('filesSelected', { count: menuFiles.length })
            : menuFiles[0].rel}
        </div>
      )}
      {items.map((item, index) =>
        item === null ? (
          <div key={`sep-${index}`} className="ws-menu-sep" role="separator" />
        ) : (
          <button
            key={item.id}
            data-testid={`ws-menu-${item.id}`}
            role="menuitem"
            className={item.danger ? 'danger' : undefined}
            disabled={item.disabled}
            onClick={() => runMenuItem(item)}
          >
            <span className="ws-menu-icon">{item.icon ? <Icon name={item.icon} /> : null}</span>
            <span className="ws-menu-label">{item.label}</span>
            {item.hint && <span className="ws-menu-hint">{item.hint}</span>}
          </button>
        ),
      )}
    </div>
  )
}
