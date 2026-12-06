import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../../api/client'
import type { GeomNode } from '../../api/types'
import { useRelayStore } from '../../domain/relay/relayStore'
import { geomTypeLabel, useLocale } from '../../i18n'
import { GeomContextMenu, type GeomMenuAnchor } from '../../mirror/GeomContextMenu'
import { clickGeomAction, dispatchGeomAction, geomTarget } from '../../mirror/geomBrowserActions'
import { sendMirror, useMirror } from '../../mirror/store'
import type { MWidget } from '../../mirror/types'
import { useLayoutStore } from '../../shell/layoutStore'
import { useStore } from '../../store'

interface TreeRow {
  geom: GeomNode
  depth: number
}

function buildRows(geoms: GeomNode[]): TreeRow[] {
  const byParent = new Map<string, GeomNode[]>()
  const idSet = new Set(geoms.map((g) => g.id))
  for (const g of geoms) {
    const parent = g.parent && idSet.has(g.parent) ? g.parent : ''
    const list = byParent.get(parent) ?? []
    list.push(g)
    byParent.set(parent, list)
  }
  const rows: TreeRow[] = []
  const visit = (parentId: string, depth: number) => {
    for (const g of byParent.get(parentId) ?? []) {
      rows.push({ geom: g, depth })
      visit(g.id, depth + 1)
    }
  }
  visit('', 0)
  return rows
}

function geomGlyph(type: string): string {
  const t = type.toLowerCase()
  if (t.includes('wing')) return '◢'
  if (t.includes('fuse') || t.includes('pod') || t.includes('body')) return '⬬'
  if (t.includes('prop') || t.includes('disk')) return '✦'
  if (t.includes('stack') || t.includes('bor')) return '▤'
  return '◇'
}

/**
 * Headless proxy for FLTK GeomBrowser's native tree_edit Fl_Input popup.
 * Preserves the exact Inputs.tsx commit/cancel/outside-click contract while
 * rendering seamlessly inline inside the Studio Structure tree.
 */
function InlineRenameInput({ editWidget }: { editWidget: MWidget }) {
  const initial = String(editWidget.v ?? '')
  const [text, setText] = useState(initial)
  const pendingRef = useRef<string | null>(initial)
  const committedRef = useRef(false)
  const inputRef = useRef<HTMLInputElement>(null)

  const commit = useCallback(
    (forceValue?: string) => {
      if (committedRef.current) return
      committedRef.current = true
      const next = forceValue !== undefined ? forceValue : (pendingRef.current ?? initial)
      pendingRef.current = null
      sendMirror({ op: 'set', id: editWidget.id, v: next })
    },
    [editWidget.id, initial],
  )

  const commitRef = useRef(commit)
  commitRef.current = commit

  useEffect(() => {
    const el = inputRef.current
    if (!el) return
    el.focus()
    el.select()
  }, [editWidget.id])

  useEffect(() => {
    let swallowUntil = 0
    const swallow = (e: MouseEvent) => {
      if (performance.now() > swallowUntil) return
      swallowUntil = 0
      e.stopImmediatePropagation()
      e.preventDefault()
    }
    const onDown = (e: PointerEvent) => {
      if (e.target === inputRef.current) return
      commitRef.current()
      swallowUntil = performance.now() + 700
    }
    document.addEventListener('pointerdown', onDown, true)
    document.addEventListener('click', swallow, true)
    return () => {
      document.removeEventListener('pointerdown', onDown, true)
      document.removeEventListener('click', swallow, true)
    }
  }, [editWidget.id])

  return (
    <input
      ref={inputRef}
      type="text"
      className="geom-rename-input"
      value={text}
      onClick={(e) => e.stopPropagation()}
      onDoubleClick={(e) => e.stopPropagation()}
      onChange={(e) => {
        pendingRef.current = e.target.value
        setText(e.target.value)
      }}
      onBlur={() => commit()}
      onKeyDown={(e) => {
        e.stopPropagation()
        if (e.key === 'Enter') {
          e.preventDefault()
          commit()
        } else if (e.key === 'Escape') {
          e.preventDefault()
          commit(initial)
        }
      }}
    />
  )
}

export function GeomTreeList({ filter }: { filter: string }) {
  const zh = useLocale((s) => s.locale === 'zh')
  const tree = useStore((s) => s.tree)
  const selectedId = useStore((s) => s.selectedId)
  const select = useStore((s) => s.select)
  const run = useStore((s) => s.run)
  const focusParams = useLayoutStore((s) => s.focusParams)
  const previewDiff = useRelayStore((s) => s.previewDiff)
  const pinned = useRelayStore((s) => s.pinned)

  const treeRef = useRef<HTMLDivElement>(null)
  const [menuAnchor, setMenuAnchor] = useState<GeomMenuAnchor | null>(null)

  // Headless native rename popup belonging to the FLTK GeomBrowser window
  const renameWidget = useMirror((s) => {
    const browser = Object.values(s.windows).find((w) => w.role === 'browser' && !w.closing)
    if (!browser) return undefined
    return Object.values(s.widgets).find((w) => w.win === browser.id && w.tree_edit && w.vis)
  })

  const manualGeomIds = useMemo(() => {
    const ids = new Set<string>()
    for (const c of previewDiff?.changed_parms ?? []) if (c.geom_id) ids.add(c.geom_id)
    for (const a of previewDiff?.added_geoms ?? []) ids.add(a.id)
    return ids
  }, [previewDiff])

  const pinnedGeomIds = useMemo(() => {
    const ids = new Set<string>()
    for (const p of Object.values(pinned)) if (p.geom_id) ids.add(p.geom_id)
    return ids
  }, [pinned])

  const activeSet = useMemo(() => new Set(tree?.active ?? []), [tree?.active])

  const rows = useMemo(() => {
    const all = buildRows(tree?.geoms ?? [])
    const needle = filter.trim().toLowerCase()
    if (!needle) return all
    return all.filter(
      (r) =>
        r.geom.name.toLowerCase().includes(needle) ||
        r.geom.type.toLowerCase().includes(needle) ||
        geomTypeLabel(r.geom.type, zh).toLowerCase().includes(needle),
    )
  }, [tree?.geoms, filter, zh])

  // Determine which row owns the active headless tree_edit rename input
  const renamingGeomId = useMemo(() => {
    if (!renameWidget || !tree) return null
    if (tree.active.length === 1) return tree.active[0]
    const rawName = String(renameWidget.v ?? '')
    const hit = tree.geoms.find((g) => g.name === rawName)
    return hit?.id ?? tree.active[0] ?? null
  }, [renameWidget, tree])

  const closeMenu = useCallback((restoreFocus = true) => {
    setMenuAnchor((cur) => {
      if (restoreFocus && cur?.origin) {
        queueMicrotask(() => cur.origin.focus({ preventScroll: true }))
      }
      return null
    })
  }, [])

  const pickGeom = (id: string, toggle: boolean) => {
    select(id)
    void run(() => api.pick(id, toggle))
  }

  const toggleVisibility = (e: React.MouseEvent, geom: GeomNode) => {
    e.stopPropagation()
    void run(async () => {
      await api.pick(geom.id, false)
      clickGeomAction(geom.shown ? 'hide' : 'show')
    })
  }

  const openMenuForRow = (geom: GeomNode, x: number, y: number) => {
    const origin = treeRef.current ?? document.body
    const alreadySelected = activeSet.has(geom.id)
    void run(async () => {
      if (!alreadySelected) {
        select(geom.id)
        await api.pick(geom.id, false)
      }
      const fresh = await api.model()
      const ids = fresh.active.length ? fresh.active : [geom.id]
      const title =
        ids.length > 1
          ? zh
            ? `已选 ${ids.length} 个部件`
            : `${ids.length} components`
          : (fresh.geoms.find((g) => g.id === ids[0])?.name ?? geom.name)
      setMenuAnchor({
        x,
        y,
        title,
        target: geomTarget(fresh, ids),
        origin,
      })
    })
  }

  const openBackgroundMenu = (x: number, y: number) => {
    const origin = treeRef.current ?? document.body
    setMenuAnchor({
      x,
      y,
      title: zh ? '模型结构' : 'Model Structure',
      origin,
    })
  }

  if (!tree) {
    return (
      <div className="outliner-empty">
        {zh ? '正在连接 OpenVSP 引擎…' : 'Connecting to OpenVSP engine…'}
      </div>
    )
  }

  if (!rows.length) {
    return (
      <div
        ref={treeRef}
        className="geom-tree outliner-empty"
        tabIndex={0}
        onContextMenu={(e) => {
          e.preventDefault()
          openBackgroundMenu(e.clientX, e.clientY)
        }}
      >
        {filter.trim()
          ? zh
            ? '未找到匹配部件'
            : 'No matching components'
          : zh
            ? '空白模型 · 点击右上角 + 添加部件，或在右侧向 AI 描述构型'
            : 'Empty model · Click + to add a component or describe one to AI'}
        {menuAnchor && <GeomContextMenu anchor={menuAnchor} close={closeMenu} />}
      </div>
    )
  }

  return (
    <>
      <div
        ref={treeRef}
        className="geom-tree"
        role="tree"
        tabIndex={0}
        aria-label={zh ? '模型结构树' : 'Model structure'}
        onContextMenu={(e) => {
          if ((e.target as HTMLElement).closest('.geom-row')) return
          e.preventDefault()
          openBackgroundMenu(e.clientX, e.clientY)
        }}
        onKeyDown={(e) => {
          if (renameWidget) return
          if (e.key === 'F2' && tree.active.length === 1) {
            e.preventDefault()
            dispatchGeomAction('rename', geomTarget(tree, tree.active))
            return
          }
          if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) {
            e.preventDefault()
            const selRow = treeRef.current?.querySelector<HTMLElement>('.geom-row.is-selected')
            const box = selRow?.getBoundingClientRect() ?? treeRef.current?.getBoundingClientRect()
            const x = box ? box.left + Math.min(box.width, 120) : 80
            const y = box ? box.top + 24 : 120
            const activeGeom = tree.geoms.find((g) => g.id === tree.active[0])
            if (activeGeom) openMenuForRow(activeGeom, x, y)
            else openBackgroundMenu(x, y)
          }
        }}
      >
        {rows.map(({ geom, depth }) => {
          const isSelected = activeSet.has(geom.id) || selectedId === geom.id
          const hasManual = manualGeomIds.has(geom.id)
          const hasPin = pinnedGeomIds.has(geom.id)
          const isRenaming = Boolean(renameWidget && renamingGeomId === geom.id)
          const typeLabel = geomTypeLabel(geom.type, zh)
          return (
            <div
              key={geom.id}
              role="treeitem"
              aria-selected={isSelected}
              className={`geom-row${isSelected ? ' is-selected' : ''}${!geom.shown ? ' is-hidden' : ''}`}
              style={{ paddingLeft: 8 + depth * 14 }}
              onClick={(e) => {
                if (isRenaming) return
                treeRef.current?.focus({ preventScroll: true })
                pickGeom(geom.id, e.shiftKey || e.metaKey || e.ctrlKey)
              }}
              onDoubleClick={() => {
                if (isRenaming) return
                pickGeom(geom.id, false)
                focusParams()
              }}
              onContextMenu={(e) => {
                e.preventDefault()
                e.stopPropagation()
                openMenuForRow(geom, e.clientX, e.clientY)
              }}
            >
              <span className="geom-glyph" aria-hidden="true">
                {geomGlyph(geom.type)}
              </span>
              {isRenaming && renameWidget ? (
                <InlineRenameInput key={renameWidget.id} editWidget={renameWidget} />
              ) : (
                <span className="geom-name" title={`${geom.name} (${typeLabel})`}>
                  {geom.name}
                </span>
              )}
              {(hasManual || hasPin) && !isRenaming && (
                <span className="geom-dots">
                  {hasManual && (
                    <span
                      className="geom-dot is-manual"
                      title={zh ? '有手动参数改动' : 'Manual edit pending'}
                    />
                  )}
                  {hasPin && (
                    <span
                      className="geom-dot is-pinned"
                      title={zh ? '含已锁定参数' : 'Has pinned parameter'}
                    />
                  )}
                </span>
              )}
              {!isRenaming && (
                <button
                  type="button"
                  className="geom-eye"
                  aria-label={geom.shown ? (zh ? '隐藏部件' : 'Hide') : zh ? '显示部件' : 'Show'}
                  title={geom.shown ? (zh ? '隐藏' : 'Hide') : zh ? '显示' : 'Show'}
                  onClick={(e) => toggleVisibility(e, geom)}
                >
                  {geom.shown ? '◉' : '○'}
                </button>
              )}
            </div>
          )
        })}
      </div>

      {menuAnchor && <GeomContextMenu anchor={menuAnchor} close={closeMenu} />}
    </>
  )
}
