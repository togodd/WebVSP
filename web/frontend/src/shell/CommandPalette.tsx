import { useEffect, useMemo, useState, useSyncExternalStore } from 'react'
import { api } from '../api/client'
import { geomTypeLabel, tSearch, useLocale, useT } from '../i18n'
import { NO_GEOMS, useStore } from '../store'
import { useLayoutStore } from './layoutStore'
import { getCommands, subscribeRegistry } from './registry'

interface PaletteItem {
  id: string
  group: string
  title: string
  shortcut?: string
  search: string
  run: () => void
}

export function CommandPalette() {
  const open = useLayoutStore((s) => s.commandPaletteOpen)
  const setOpen = useLayoutStore((s) => s.setCommandPaletteOpen)
  const focusParams = useLayoutStore((s) => s.focusParams)
  const locale = useLocale((s) => s.locale)
  const t = useT()
  const geoms = useStore((s) => s.tree?.geoms ?? NO_GEOMS)
  const run = useStore((s) => s.run)
  const select = useStore((s) => s.select)

  const registered = useSyncExternalStore(subscribeRegistry, getCommands, getCommands)
  const [query, setQuery] = useState('')
  const [cursor, setCursor] = useState(0)
  const [prevOpen, setPrevOpen] = useState(open)
  if (open !== prevOpen) {
    setPrevOpen(open)
    if (open) {
      setQuery('')
      setCursor(0)
    }
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setOpen(!useLayoutStore.getState().commandPaletteOpen)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [setOpen])

  const items = useMemo<PaletteItem[]>(() => {
    const cmds: PaletteItem[] = registered.map((c) => ({
      id: c.id,
      group: t(c.groupKey),
      title: t(c.titleKey),
      shortcut: c.shortcut,
      search: `${tSearch(c.titleKey)} ${tSearch(c.groupKey)} ${c.keywords ?? ''}`.toLowerCase(),
      run: c.run,
    }))
    const geomItems: PaletteItem[] = geoms.map((g) => {
      const typeText = geomTypeLabel(g.type, locale)
      return {
        id: `geom:${g.id}`,
        group: t('cmd.partGroup'),
        title: `${g.name} (${typeText})`,
        search: `${g.name} ${g.type} ${geomTypeLabel(g.type, 'en')} ${geomTypeLabel(g.type, 'zh')}`.toLowerCase(),
        run: () => {
          select(g.id)
          void run(() => api.pick(g.id, false))
          focusParams()
        },
      }
    })
    const all = [...cmds, ...geomItems]
    const needle = query.trim().toLowerCase()
    if (!needle) return all.slice(0, 20)
    return all.filter((it) => it.search.includes(needle)).slice(0, 24)
  }, [registered, geoms, locale, t, query, select, run, focusParams])

  if (!open) return null

  const execute = (item?: PaletteItem) => {
    if (!item) return
    setOpen(false)
    item.run()
  }

  return (
    <div className="cmd-backdrop" onPointerDown={() => setOpen(false)}>
      <div
        className="cmd-dialog"
        role="dialog"
        aria-modal="true"
        aria-label={t('cmd.dialogAria')}
        onPointerDown={(e) => e.stopPropagation()}
      >
        <input
          className="cmd-input"
          autoFocus
          value={query}
          onChange={(e) => {
            setQuery(e.target.value)
            setCursor(0)
          }}
          onKeyDown={(e) => {
            if (e.key === 'Escape') {
              e.preventDefault()
              setOpen(false)
            } else if (e.key === 'ArrowDown') {
              e.preventDefault()
              setCursor((c) => Math.min(items.length - 1, c + 1))
            } else if (e.key === 'ArrowUp') {
              e.preventDefault()
              setCursor((c) => Math.max(0, c - 1))
            } else if (e.key === 'Enter') {
              e.preventDefault()
              execute(items[cursor])
            }
          }}
          placeholder={t('cmd.placeholder')}
        />
        <div className="cmd-list">
          {items.length === 0 ? (
            <div className="outliner-empty">{t('cmd.empty')}</div>
          ) : (
            items.map((item, i) => (
              <button
                key={item.id}
                type="button"
                className={`cmd-item${i === cursor ? ' is-selected' : ''}`}
                onMouseEnter={() => setCursor(i)}
                onClick={() => execute(item)}
              >
                <span>
                  <span className="cmd-item-group">{item.group}</span>
                  <span>{item.title}</span>
                </span>
                {item.shortcut && <span className="cmd-item-kbd">{item.shortcut}</span>}
              </button>
            ))
          )}
        </div>
      </div>
    </div>
  )
}
