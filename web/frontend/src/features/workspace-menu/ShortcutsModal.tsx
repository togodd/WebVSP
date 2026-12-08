/**
 * Keyboard Shortcuts Reference & Keymap Switcher Modal (E2):
 * - Opens via `?`, Command Palette (`shortcuts.open`), Topbar `?` button, or WorkspaceMenu.
 * - Uses unified i18n `useT()` keys (`keys.*` + `studio.keys.*`) with bilingual EN+ZH search index.
 * - Allows instant switching between Studio CAD (default, preserves OpenVSP R/X),
 *   OpenVSP Classic (passes all native single-letter shortcuts through), and Blender Compatible.
 */
import { useEffect, useRef, useState } from 'react'
import { Button } from '../../design-system/primitives'
import { tSearch, useT, type I18nKey } from '../../i18n'
import { useLayoutStore, type KeymapScheme } from '../../shell/layoutStore'
import './menu.css'

const KEYMAP_OPTIONS: Array<{ id: KeymapScheme; labelKey: 'studio.keymap.studio' | 'studio.keymap.openvsp' | 'studio.keymap.blender' }> = [
  { id: 'studio', labelKey: 'studio.keymap.studio' },
  { id: 'openvsp', labelKey: 'studio.keymap.openvsp' },
  { id: 'blender', labelKey: 'studio.keymap.blender' },
]

function bilingualSearchText(key: I18nKey): string {
  return tSearch(key).toLowerCase()
}

export function ShortcutsModal() {
  const open = useLayoutStore((s) => s.shortcutsOpen)
  const setOpen = useLayoutStore((s) => s.setShortcutsOpen)
  if (!open) return null
  return <ShortcutsModalBody setOpen={setOpen} />
}

function ShortcutsModalBody({ setOpen }: { setOpen: (open: boolean) => void }) {
  const keymap = useLayoutStore((s) => s.keymap)
  const setKeymap = useLayoutStore((s) => s.setKeymap)
  const t = useT()
  const [query, setQuery] = useState('')
  const searchInputRef = useRef<HTMLInputElement>(null)
  const queryRef = useRef(query)
  useEffect(() => {
    queryRef.current = query
  })

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.isComposing || e.keyCode === 229 || e.defaultPrevented) return
      if (e.key === 'Escape') {
        if (document.activeElement === searchInputRef.current && queryRef.current.trim()) {
          e.preventDefault()
          setQuery('')
          return
        }
        setOpen(false)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [setOpen])

  const row = (keys: string, key: I18nKey) => ({
    keys,
    desc: t(key),
    haystack: `${keys.toLowerCase()} ${bilingualSearchText(key)}`,
  })

  const sec = (titleKey: I18nKey, rows: Array<{ keys: string; desc: string; haystack: string }>) => ({
    title: t(titleKey),
    titleHaystack: bilingualSearchText(titleKey),
    rows,
  })

  const sections = [
    sec('studio.keys.global', [
      row('⌘K / Ctrl+K', 'studio.keys.cmdPalette'),
      row('Ctrl+Z / Ctrl+Y', 'studio.keys.undoRedo'),
      row('Ctrl+`', 'studio.keys.pythonDeck'),
      row('?', 'studio.keys.help'),
      ...(keymap !== 'openvsp' ? [row('B', 'studio.keys.boxSelect')] : []),
      ...(keymap !== 'blender'
        ? [row('R', 'studio.keys.openvspCor'), row('X', 'studio.keys.openvspFront')]
        : []),
    ]),
    sec('keys.selectShow', [
      row('Click', 'keys.click'),
      row('Shift+Click', 'keys.shiftClick'),
      ...(keymap !== 'openvsp'
        ? [
            row('A', 'keys.a'),
            row('Alt+A', 'keys.altA'),
            row('H', 'keys.h'),
            row('Shift+H', 'keys.shiftH'),
            row('Alt+H', 'keys.altH'),
            row('Z', 'keys.z'),
            row('Shift+Z', 'keys.shiftZ'),
          ]
        : []),
    ]),
    sec('keys.moveRotate', [
      ...(keymap === 'blender'
        ? [row('G', 'keys.g'), row('R', 'keys.r'), row('X / Delete', 'keys.xDel')]
        : keymap === 'studio'
          ? [row('Shift+G', 'keys.g'), row('Shift+R', 'keys.r'), row('Delete', 'keys.xDel')]
          : [row('Delete', 'keys.xDel')]),
      ...(keymap !== 'openvsp'
        ? [
            row('Shift+D', 'keys.shiftD'),
            row('X / Y / Z', 'keys.xyz'),
            row('Enter / Click', 'keys.enter'),
            row('Esc / Right-Click', 'keys.esc'),
            row('Ctrl', 'keys.ctrl'),
          ]
        : []),
    ]),
    sec('keys.view', [
      row('1 / 3 / 7', 'keys.137'),
      row('5', 'keys.5'),
      row('2 / 4 / 6 / 8', 'keys.2468'),
      row('9', 'keys.9'),
      row('F / Home', 'keys.fit'),
      row('C', 'keys.c'),
      row('Drag', 'keys.drag'),
      row('Right-Drag', 'keys.rightDrag'),
      row('Scroll', 'keys.wheel'),
    ]),
  ]

  return (
    <div className="studio-modal-backdrop" onPointerDown={() => setOpen(false)}>
      <div
        className="studio-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t('keys.title')}
        data-testid="shortcuts-modal"
        style={{ width: 'min(620px, 94vw)' }}
        onPointerDown={(e) => e.stopPropagation()}
      >
        <div className="studio-modal-head">
          <h2>{t('keys.title')}</h2>
          <Button variant="ghost" size="xs" iconOnly aria-label={t('window.close')} onClick={() => setOpen(false)}>
            ✕
          </Button>
        </div>

        <div className="studio-modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="settings-row">
            <div className="settings-row-info">
              <span className="settings-row-title">{t('studio.keymap.label')}</span>
            </div>
            <select
              className="settings-select"
              data-testid="shortcuts-keymap-select"
              aria-label={t('studio.keymap.label')}
              value={keymap}
              onChange={(e) => setKeymap(e.target.value as KeymapScheme)}
            >
              {KEYMAP_OPTIONS.map((opt) => (
                <option key={opt.id} value={opt.id}>
                  {t(opt.labelKey)}
                </option>
              ))}
            </select>
          </div>

          <input
            ref={searchInputRef}
            type="search"
            className="deck-input"
            data-testid="shortcuts-search-input"
            placeholder={t('shortcuts.searchPlaceholder')}
            aria-label={t('shortcuts.searchAria')}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            style={{ width: '100%' }}
          />

          {(() => {
            const q = query.trim().toLowerCase()
            const filtered = q
              ? sections
                  .map((s) => {
                    const secMatches = s.titleHaystack.includes(q)
                    const rows = secMatches ? s.rows : s.rows.filter((r) => r.haystack.includes(q))
                    return { ...s, rows }
                  })
                  .filter((s) => s.rows.length > 0)
              : sections
            if (filtered.length === 0) {
              return (
                <div
                  data-testid="shortcuts-empty-state"
                  style={{ fontSize: 12, color: 'var(--text-muted)', textAlign: 'center', padding: '16px 0' }}
                >
                  {t('shortcuts.empty', { query: query.trim() })}
                </div>
              )
            }
            return (
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(250px, 1fr))', gap: 10 }}>
                {filtered.map((s) => (
                  <div key={s.title} className="settings-card" style={{ gap: 6 }}>
                    <span className="settings-row-title">{s.title}</span>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                      {s.rows.map((r) => (
                        <div
                          key={`${s.title}-${r.keys}`}
                          style={{
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            gap: 8,
                            fontSize: 11.5,
                            color: 'var(--text-secondary)',
                          }}
                        >
                          <span>{r.desc}</span>
                          <kbd
                            style={{
                              padding: '1px 5px',
                              borderRadius: 4,
                              background: 'var(--bg-canvas)',
                              border: '1px solid var(--border-default)',
                              fontFamily: 'var(--font-mono)',
                              fontSize: 10,
                              color: 'var(--text-primary)',
                              whiteSpace: 'nowrap',
                            }}
                          >
                            {r.keys}
                          </kbd>
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </div>
            )
          })()}
        </div>
      </div>
    </div>
  )
}
