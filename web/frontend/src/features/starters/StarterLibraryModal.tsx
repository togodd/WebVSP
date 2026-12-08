/**
 * Optional Starter Library Modal (Phase A M2 · B4):
 * Non-mandatory gallery showcasing:
 *  1) 10 OpenVSP native `.vsppart` custom scripts (`/CustomScripts/`)
 *  2) 8 curated reference aircraft configurations (5 procedural + 3 public `.vsp3` models)
 *  3) Personal user templates saved under `/work/_templates/*.vsp3`
 */
import { useEffect, useState } from 'react'
import { api } from '../../api/client'
import { Button } from '../../design-system/primitives'
import { useT } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'
import { useStore } from '../../store'
import {
  CUSTOM_VSPPART_CATALOG,
  deletePersonalTemplate,
  listPersonalTemplates,
  openPersonalTemplate,
  resetTransientModelState,
  saveCurrentAsPersonalTemplate,
  STARTER_CONFIGS,
  type PersonalTemplate,
} from './starterRecipes'

type LibraryTab = 'parts' | 'configs' | 'personal'

export function StarterLibraryModal() {
  const open = useLayoutStore((s) => s.starterLibraryOpen)
  const setOpen = useLayoutStore((s) => s.setStarterLibraryOpen)
  if (!open) return null
  return <StarterLibraryModalBody setOpen={setOpen} />
}

function StarterLibraryModalBody({ setOpen }: { setOpen: (open: boolean) => void }) {
  const t = useT()
  const run = useStore((s) => s.run)
  const loadTree = useStore((s) => s.loadTree)
  const refitAll = useStore((s) => s.refitAll)
  const geomCount = useStore((s) => s.tree?.geoms.length ?? 0)
  const isDirty = useStore((s) => Boolean(s.tree?.dirty))

  const [tab, setTab] = useState<LibraryTab>('parts')
  const [busy, setBusy] = useState(false)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')
  const [templates, setTemplates] = useState<PersonalTemplate[]>([])
  const [saveName, setSaveName] = useState('')
  const [pendingConfig, setPendingConfig] = useState<(typeof STARTER_CONFIGS)[number] | null>(null)

  const refreshTemplates = async () => {
    try {
      setTemplates(await listPersonalTemplates())
    } catch {
      setTemplates([])
    }
  }

  useEffect(() => {
    let active = true
    void listPersonalTemplates()
      .then((list) => {
        if (active) setTemplates(list)
      })
      .catch(() => {
        if (active) setTemplates([])
      })
    return () => {
      active = false
    }
  }, [])

  const handleInsertPart = async (type: string) => {
    setBusy(true)
    setError('')
    setStatus('')
    try {
      await run(async () => {
        await api.addGeom(type)
        await loadTree()
      })
      setStatus(t('starter.insertedPart', { type }))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const executeLoadConfig = async (cfg: (typeof STARTER_CONFIGS)[number]) => {
    setPendingConfig(null)
    setBusy(true)
    setError('')
    setStatus('')
    try {
      await run(async () => {
        resetTransientModelState()
        await cfg.build()
        await loadTree()
        refitAll()
      })
      setOpen(false)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  const handleLoadConfig = (cfg: (typeof STARTER_CONFIGS)[number]) => {
    if (isDirty && geomCount > 0) {
      setPendingConfig(cfg)
      return
    }
    void executeLoadConfig(cfg)
  }

  const handleSaveTemplate = async () => {
    if (!geomCount) {
      setError(t('starter.errEmptyModel'))
      return
    }
    setBusy(true)
    setError('')
    setStatus('')
    try {
      const saved = await saveCurrentAsPersonalTemplate(saveName || `template_${Date.now()}`)
      setSaveName('')
      await refreshTemplates()
      setStatus(t('starter.savedTemplate', { name: saved.name }))
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div
      className="studio-modal-backdrop"
      onPointerDown={(e) => {
        if (e.target === e.currentTarget && !busy) setOpen(false)
      }}
    >
      <div
        className="studio-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t('starter.modalAria')}
        data-testid="starter-library-modal"
        style={{ width: 'min(720px, 94vw)' }}
        onPointerDown={(e) => e.stopPropagation()}
      >
        <div className="studio-modal-head">
          <h2>{t('starter.modalTitle')}</h2>
          <Button variant="ghost" size="xs" iconOnly disabled={busy} onClick={() => setOpen(false)}>
            ✕
          </Button>
        </div>

        <div className="studio-modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <div style={{ display: 'flex', gap: 6, borderBottom: '1px solid var(--border-subtle)', paddingBottom: 8 }}>
            <Button
              variant={tab === 'parts' ? 'accent' : 'ghost'}
              size="xs"
              data-testid="starter-tab-parts"
              onClick={() => setTab('parts')}
            >
              {t('starter.tabParts', { count: CUSTOM_VSPPART_CATALOG.length })}
            </Button>
            <Button
              variant={tab === 'configs' ? 'accent' : 'ghost'}
              size="xs"
              data-testid="starter-tab-configs"
              onClick={() => setTab('configs')}
            >
              {t('starter.tabConfigs', { count: STARTER_CONFIGS.length })}
            </Button>
            <Button
              variant={tab === 'personal' ? 'accent' : 'ghost'}
              size="xs"
              data-testid="starter-tab-personal"
              onClick={() => setTab('personal')}
            >
              {t('starter.tabPersonal', { count: templates.length })}
            </Button>
          </div>

          {error && <div className="files-banner is-error" role="alert">{error}</div>}
          {status && <div className="files-banner" role="status" data-testid="starter-status">{status}</div>}
          {pendingConfig && (
            <div
              className="files-banner"
              role="alert"
              data-testid="starter-dirty-confirm"
              style={{
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 8,
                background: 'rgba(245, 158, 11, 0.14)',
                borderColor: 'rgba(245, 158, 11, 0.45)',
              }}
            >
              <span>
                {t('starter.dirtyConfirm', { name: t(pendingConfig.nameKey) })}
              </span>
              <span style={{ display: 'inline-flex', gap: 6, flexShrink: 0 }}>
                <Button variant="ghost" size="xs" disabled={busy} onClick={() => setPendingConfig(null)}>
                  {t('starter.cancel')}
                </Button>
                <Button
                  variant="accent"
                  size="xs"
                  disabled={busy}
                  data-testid="starter-dirty-confirm-btn"
                  onClick={() => void executeLoadConfig(pendingConfig)}
                >
                  {t('starter.replaceAndLoad')}
                </Button>
              </span>
            </div>
          )}

          {tab === 'parts' && (
            <div
              data-testid="starter-parts-grid"
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(auto-fill, minmax(205px, 1fr))',
                gap: 8,
                maxHeight: 360,
                overflowY: 'auto',
              }}
            >
              {CUSTOM_VSPPART_CATALOG.map((item) => (
                <div
                  key={item.type}
                  style={{
                    padding: 10,
                    borderRadius: 6,
                    border: '1px solid var(--border-subtle)',
                    background: 'rgba(255,255,255,0.03)',
                    display: 'flex',
                    flexDirection: 'column',
                    justifyContent: 'space-between',
                    gap: 6,
                  }}
                >
                  <div>
                    <div style={{ fontSize: 10, color: 'var(--text-muted)' }}>
                      {t(item.categoryKey)} · <code>{item.type}.vsppart</code>
                    </div>
                    <div style={{ fontWeight: 600, fontSize: 12, marginTop: 2 }}>
                      {t(item.nameKey)}
                    </div>
                    <div style={{ fontSize: 11, color: 'var(--text-secondary)', marginTop: 4, lineHeight: 1.4 }}>
                      {t(item.descKey)}
                    </div>
                  </div>
                  <Button
                    variant="subtle"
                    size="xs"
                    disabled={busy}
                    data-testid={`starter-insert-part-${item.type}`}
                    onClick={() => void handleInsertPart(item.type)}
                  >
                    + {t('starter.insertIntoModel')}
                  </Button>
                </div>
              ))}
            </div>
          )}

          {tab === 'configs' && (
            <div
              data-testid="starter-configs-list"
              style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 360, overflowY: 'auto' }}
            >
              {STARTER_CONFIGS.map((cfg) => (
                <div
                  key={cfg.id}
                  style={{
                    padding: 10,
                    borderRadius: 6,
                    border: '1px solid var(--border-subtle)',
                    background: 'rgba(255,255,255,0.03)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 12,
                  }}
                >
                  <div>
                    <div style={{ fontSize: 10, color: 'var(--text-muted)' }}>
                      {t(cfg.categoryKey)}
                    </div>
                    <div style={{ fontWeight: 600, fontSize: 12.5 }}>
                      {t(cfg.nameKey)}
                    </div>
                    <div style={{ fontSize: 11, color: 'var(--text-secondary)', marginTop: 2 }}>
                      {t(cfg.descKey)}
                    </div>
                  </div>
                  <Button
                    variant="accent"
                    size="xs"
                    disabled={busy}
                    data-testid={`starter-load-config-${cfg.id}`}
                    onClick={() => void handleLoadConfig(cfg)}
                  >
                    {t('starter.createConfig')}
                  </Button>
                </div>
              ))}
            </div>
          )}

          {tab === 'personal' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div style={{ display: 'flex', gap: 6 }}>
                <input
                  type="text"
                  value={saveName}
                  data-testid="starter-personal-name-input"
                  placeholder={t('starter.templateNamePlaceholder')}
                  onChange={(e) => setSaveName(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') void handleSaveTemplate()
                  }}
                  style={{ flex: 1, fontSize: 12, padding: '4px 8px', borderRadius: 4 }}
                />
                <Button
                  variant="accent"
                  size="xs"
                  disabled={busy || !geomCount}
                  data-testid="starter-personal-save-btn"
                  onClick={() => void handleSaveTemplate()}
                >
                  {t('starter.saveCurrentModel')}
                </Button>
              </div>

              {templates.length === 0 ? (
                <div style={{ color: 'var(--text-muted)', fontSize: 12, padding: '16px 0', textAlign: 'center' }}>
                  {t('starter.noPersonalTemplates')}
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 280, overflowY: 'auto' }}>
                  {templates.map((tpl) => (
                    <div
                      key={tpl.path}
                      data-testid={`starter-personal-row-${tpl.name}`}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 8,
                        padding: '6px 10px',
                        borderRadius: 6,
                        border: '1px solid var(--border-subtle)',
                        background: 'rgba(255,255,255,0.03)',
                      }}
                    >
                      <div>
                        <div style={{ fontSize: 12, fontWeight: 500 }}>{tpl.name}</div>
                        <div style={{ fontSize: 10, color: 'var(--text-muted)' }}>
                          {(tpl.size / 1024).toFixed(1)} KB · {tpl.path}
                        </div>
                      </div>
                      <div style={{ display: 'flex', gap: 4 }}>
                        <Button
                          variant="subtle"
                          size="xs"
                          disabled={busy}
                          onClick={() => {
                            setBusy(true)
                            void openPersonalTemplate(tpl.path)
                              .then(() => setOpen(false))
                              .catch((err) => setError(err instanceof Error ? err.message : String(err)))
                              .finally(() => setBusy(false))
                          }}
                        >
                          {t('starter.open')}
                        </Button>
                        <Button
                          variant="ghost"
                          size="xs"
                          disabled={busy}
                          onClick={() => {
                            void deletePersonalTemplate(tpl.path).then(() => refreshTemplates())
                          }}
                        >
                          ✕
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
