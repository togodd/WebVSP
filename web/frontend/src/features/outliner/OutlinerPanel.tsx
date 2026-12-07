import { useState } from 'react'
import { api } from '../../api/client'
import { Button, Popover } from '../../design-system/primitives'
import { geomTypeLabel, useLocale } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'
import { useStore } from '../../store'
import { BranchFilesList } from './BranchFilesList'
import { GeomTreeList } from './GeomTreeList'
import { SetsSurfaceBar } from './SetsSurfaceBar'
import './outliner.css'

const COMMON_TYPES = ['WING', 'FUSELAGE', 'POD', 'PROP', 'STACK', 'BODYOFREVOLUTION', 'BLANK']

export function OutlinerPanel() {
  const zh = useLocale((s) => s.locale === 'zh')
  const geomTypes = useStore((s) => s.geomTypes)
  const run = useStore((s) => s.run)
  const loadTree = useStore((s) => s.loadTree)

  const [tab, setTab] = useState<'structure' | 'files'>('structure')
  const [searchOpen, setSearchOpen] = useState(false)
  const [filter, setFilter] = useState('')
  const [addOpen, setAddOpen] = useState(false)

  const orderedTypes = (() => {
    const all = geomTypes.length ? geomTypes : COMMON_TYPES
    const priority = new Set(COMMON_TYPES)
    return [
      ...COMMON_TYPES.filter((t) => all.includes(t)),
      ...all.filter((t) => !priority.has(t)),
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
    <aside className="outliner" aria-label={zh ? '模型与文件大纲' : 'Model outliner'}>
      <div className="outliner-head">
        <div className="outliner-tabs" role="tablist">
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'structure'}
            className={`outliner-tab${tab === 'structure' ? ' is-active' : ''}`}
            onClick={() => setTab('structure')}
          >
            {zh ? '结构' : 'Structure'}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === 'files'}
            data-testid="workspace-open"
            className={`outliner-tab${tab === 'files' ? ' is-active' : ''}`}
            onClick={() => setTab('files')}
          >
            {zh ? '文件' : 'Files'}
          </button>
        </div>

        <div className="outliner-tools">
          <Button
            variant="ghost"
            size="xs"
            iconOnly
            title={zh ? '搜索过滤' : 'Filter'}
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
                title={zh ? '打开构型起点库与原生 .vsppart 部件库' : 'Open Starter Library & .vsppart gallery'}
                onClick={() => useLayoutStore.getState().setStarterLibraryOpen(true)}
              >
                {zh ? '起点库' : 'Lib'}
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
                  title={zh ? '添加 OpenVSP 原生部件' : 'Add native component'}
                >
                  +
                </Button>
              }
            >
              <div className="add-geom-list">
                {orderedTypes.map((type) => {
                  const localized = geomTypeLabel(type, zh)
                  const showCode = zh && localized.toUpperCase() !== type.toUpperCase()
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
                ? zh
                  ? '搜索部件名或类型…'
                  : 'Filter components…'
                : zh
                  ? '搜索工作区文件…'
                  : 'Filter files…'
            }
          />
        </div>
      )}

      <div className="outliner-body" id={tab === 'files' ? 'right-pane-workspace' : undefined}>
        {tab === 'structure' ? <GeomTreeList filter={filter} /> : <BranchFilesList filter={filter} />}
      </div>

      {tab === 'structure' && <SetsSurfaceBar />}
    </aside>
  )
}
