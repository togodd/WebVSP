/**
 * Keyboard Shortcuts Reference & Keymap Switcher Modal (E2):
 * - Opens via `?`, Command Palette (`shortcuts.open`), Topbar `?` button, or WorkspaceMenu.
 * - Uses unified i18n `useT()` keys (`keys.*` + `studio.keys.*`).
 * - Allows instant switching between Studio CAD (default, preserves OpenVSP R/X),
 *   OpenVSP Classic (passes all native single-letter shortcuts through), and Blender Compatible.
 */
import { useEffect } from 'react'
import { Button } from '../../design-system/primitives'
import { useT } from '../../i18n'
import { useLayoutStore, type KeymapScheme } from '../../shell/layoutStore'
import './menu.css'

const KEYMAP_OPTIONS: Array<{ id: KeymapScheme; labelKey: 'studio.keymap.studio' | 'studio.keymap.openvsp' | 'studio.keymap.blender' }> = [
  { id: 'studio', labelKey: 'studio.keymap.studio' },
  { id: 'openvsp', labelKey: 'studio.keymap.openvsp' },
  { id: 'blender', labelKey: 'studio.keymap.blender' },
]

export function ShortcutsModal() {
  const open = useLayoutStore((s) => s.shortcutsOpen)
  const setOpen = useLayoutStore((s) => s.setShortcutsOpen)
  const keymap = useLayoutStore((s) => s.keymap)
  const setKeymap = useLayoutStore((s) => s.setKeymap)
  const t = useT()

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, setOpen])

  if (!open) return null

  const sections: Array<{ title: string; rows: Array<{ keys: string; desc: string }> }> = [
    {
      title: t('studio.keys.global'),
      rows: [
        { keys: '⌘K / Ctrl+K', desc: t('studio.keys.cmdPalette') },
        { keys: 'Ctrl+Z / Ctrl+Y', desc: t('studio.keys.undoRedo') },
        { keys: 'Ctrl+`', desc: t('studio.keys.pythonDeck') },
        { keys: '?', desc: t('studio.keys.help') },
        ...(keymap !== 'openvsp' ? [{ keys: 'B', desc: t('studio.keys.boxSelect') }] : []),
        ...(keymap !== 'blender'
          ? [
              { keys: 'R', desc: t('studio.keys.openvspCor') },
              { keys: 'X', desc: t('studio.keys.openvspFront') },
            ]
          : []),
      ],
    },
    {
      title: t('keys.selectShow'),
      rows: [
        { keys: 'Click', desc: t('keys.click') },
        { keys: 'Shift+Click', desc: t('keys.shiftClick') },
        ...(keymap !== 'openvsp'
          ? [
              { keys: 'A', desc: t('keys.a') },
              { keys: 'Alt+A', desc: t('keys.altA') },
              { keys: 'H', desc: t('keys.h') },
              { keys: 'Shift+H', desc: t('keys.shiftH') },
              { keys: 'Alt+H', desc: t('keys.altH') },
              { keys: 'Z', desc: t('keys.z') },
              { keys: 'Shift+Z', desc: t('keys.shiftZ') },
            ]
          : []),
      ],
    },
    {
      title: t('keys.moveRotate'),
      rows: [
        ...(keymap === 'blender'
          ? [
              { keys: 'G', desc: t('keys.g') },
              { keys: 'R', desc: t('keys.r') },
              { keys: 'X / Delete', desc: t('keys.xDel') },
            ]
          : keymap === 'studio'
            ? [
                { keys: 'Shift+G', desc: t('keys.g') },
                { keys: 'Shift+R', desc: t('keys.r') },
                { keys: 'Delete', desc: t('keys.xDel') },
              ]
            : [{ keys: 'Delete', desc: t('keys.xDel') }]),
        ...(keymap !== 'openvsp'
          ? [
              { keys: 'Shift+D', desc: t('keys.shiftD') },
              { keys: 'X / Y / Z', desc: t('keys.xyz') },
              { keys: 'Enter / Click', desc: t('keys.enter') },
              { keys: 'Esc / Right-Click', desc: t('keys.esc') },
              { keys: 'Ctrl', desc: t('keys.ctrl') },
            ]
          : []),
      ],
    },
    {
      title: t('keys.view'),
      rows: [
        { keys: '1 / 3 / 7', desc: t('keys.137') },
        { keys: '5', desc: t('keys.5') },
        { keys: '2 / 4 / 6 / 8', desc: t('keys.2468') },
        { keys: '9', desc: t('keys.9') },
        { keys: 'F / Home', desc: t('keys.fit') },
        { keys: 'C', desc: t('keys.c') },
        { keys: 'Drag', desc: t('keys.drag') },
        { keys: 'Right-Drag', desc: t('keys.rightDrag') },
        { keys: 'Scroll', desc: t('keys.wheel') },
      ],
    },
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

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(250px, 1fr))', gap: 10 }}>
            {sections.map((sec) => (
              <div key={sec.title} className="settings-card" style={{ gap: 6 }}>
                <span className="settings-row-title">{sec.title}</span>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  {sec.rows.map((row) => (
                    <div
                      key={`${sec.title}-${row.keys}`}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 8,
                        fontSize: 11.5,
                        color: 'var(--text-secondary)',
                      }}
                    >
                      <span>{row.desc}</span>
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
                        {row.keys}
                      </kbd>
                    </div>
                  ))}
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  )
}
