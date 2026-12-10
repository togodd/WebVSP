import { useState } from 'react'
import { useLiveSyncStore } from '../../agent/liveSync'
import { api } from '../../api/client'
import { Button, Popover } from '../../design-system/primitives'
import { geomTypeLabel, useLocale, useT } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'
import { useStore } from '../../store'
import { BranchFilesList } from './BranchFilesList'
import { GeomTreeList } from './GeomTreeList'
import { SaveAsComponentForm } from './SaveAsComponentForm'
import { SetsSurfaceBar } from './SetsSurfaceBar'
import './outliner.css'

const COMMON_TYPES = ['WING', 'FUSELAGE', 'POD', 'PROP', 'STACK', 'BODYOFREVOLUTION', 'BLANK']

export function OutlinerPanel() {
  const locale = useLocale((s) => s.locale)
  const t = useT()
  const geomTypes = useStore((s) => s.geomTypes)
  const run = useStore((s) => s.run)
  const loadTree = useStore((s) => s.loadTree)
  const aiSyncing = useLiveSyncStore((s) => s.syncing)

  const [tab, setTab] = useState<'structure' | 'files'>('structure')
  const [searchOpen, setSearchOpen] = useState(false)
  const [filter, setFilter] = useState('')
  const [addOpen, setAddOpen] = useState(false)
  const [saveComponentOpen, setSaveComponentOpen] = useState(false)
  const [saveComponentStatus, setSaveComponentStatus] = useState('')

  const orderedTypes = (() => {
    const all = geomTypes.length ? geomTypes : COMMON_TYPES
    const priority = new Set(COMMON_TYPES)
    return [
      ...COMMON_TYPES.filter((type) => all.includes(type)),
      ...all.filter((type) => !priority.has(type)),
    ]
  })()

  const addGeom = (type: string) => {
    setAddOpen(false)
    void run(async () => {
      await api.addGeom(type)
      await loadTree()
    })
  }

  return (
    <aside className="outliner" aria-label={t('outliner.aria')}>
      <div className="outliner-head">
        <div className="outliner-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'structure'}
            className={`outliner-tab${tab === 'structure' ? ' is-active' : ''}`}
            onClick={() => setTab('structure')}
          >
            {t('outliner.tabStructure')}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'files'}
            data-testid="workspace-open"
            className={`outliner-tab${tab === 'files' ? ' is-active' : ''}`}
            onClick={() => setTab('files')}
          >
            {t('outliner.tabFiles')}
          </button>
        </div>

        <div className="outliner-tools">
          {aiSyncing && (
            <span
              className="outliner-sync-badge"
              data-testid="outliner-ai-syncing"
              title={t('outliner.aiSyncingTitle')}
            >
              {t('outliner.aiSyncing')}
            </span>
          )}
          <Button
            variant="ghost"
            size="xs"
            iconOnly
            title={t('outliner.filter')}
            aria-pressed={searchOpen}
            onClick={() => {
              setSearchOpen((v) => !v)
              if (searchOpen) setFilter('')
            }}
          >
            ⌕
          </Button>
          {tab === 'structure' && (
            <>
              <Button
                variant="ghost"
                size="xs"
                data-testid="outliner-library-btn"
                title={t('outliner.openLibraryTitle')}
                onClick={() => useLayoutStore.getState().setStarterLibraryOpen(true)}
              >
                {t('outliner.libraryBtn')}
              </Button>
              <Button
                variant="ghost"
                size="xs"
                iconOnly
                data-testid="outliner-save-component-btn"
                title={t('outliner.saveAsComponentTitle')}
                aria-label={t('outliner.saveAsComponentTitle')}
                aria-pressed={saveComponentOpen}
                onClick={() => {
                  setSaveComponentOpen((open) => !open)
                  setSaveComponentStatus('')
                }}
              >
                ⤓
              </Button>
              <Popover
              open={addOpen}
              onOpenChange={setAddOpen}
              align="left"
              trigger={
                <Button
                  variant="ghost"
                  size="xs"
                  iconOnly
                  title={t('outliner.addComponentTitle')}
                >
                  +
                </Button>
              }
            >
              <div className="add-geom-list">
                {orderedTypes.map((type) => {
                  const localized = geomTypeLabel(type, locale)
                  const showCode = locale === 'zh' && localized.toUpperCase() !== type.toUpperCase()
                  return (
                    <button
                      key={type}
                      type="button"
                      className="add-geom-item"
                      onClick={() => addGeom(type)}
                    >
                      <span>{localized}</span>
                      {showCode && <span className="add-geom-code">{type}</span>}
                    </button>
                  )
                })}
                </div>
              </Popover>
            </>
          )}
        </div>
      </div>

      {searchOpen && (
        <div className="outliner-search">
          <input
            type="search"
            autoFocus
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            placeholder={
              tab === 'structure'
                ? t('outliner.filterComponents')
                : t('outliner.filterFiles')
            }
          />
        </div>
      )}

      {saveComponentStatus && tab === 'structure' && (
        <div className="files-banner" role="status" data-testid="outliner-save-component-status">{saveComponentStatus}</div>
      )}

      {tab === 'structure' && saveComponentOpen && (
        <SaveAsComponentForm
          onClose={() => setSaveComponentOpen(false)}
          onSaved={(name) => {
            setSaveComponentOpen(false)
            setSaveComponentStatus(t('outliner.saveComponentSaved', { name }))
          }}
        />
      )}

      <div className="outliner-body" id={tab === 'files' ? 'right-pane-workspace' : undefined}>
        {tab === 'structure' ? <GeomTreeList filter={filter} /> : <BranchFilesList filter={filter} />}
      </div>

      {tab === 'structure' && <SetsSurfaceBar />}
    </aside>
  )
}
