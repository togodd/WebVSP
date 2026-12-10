import { useCallback,useContext,useRef,useState } from 'react'
import { api } from '../../api/client'
import { displayBrowserCell, t } from '../../i18n'
import { useStore } from '../../store'
import { GeomContextMenu,type GeomMenuAnchor } from '../GeomContextMenu'
import { browserCell,modsOf } from '../fltk'
import { dispatchGeomAction,geomCommandsAvailable,geomTarget,nativeTreeItemClick,sameSelection,targetMatches } from '../geomBrowserActions'
import { sendMirror,useMirror } from '../store'
import type { MWidget,TreeItem } from '../types'
import { WindowContext } from '../windowContext'
import { OutsideLabel } from './shared'
import { insideLabel } from './widgetUtils'

export function BrowserBody({ w }: { w: MWidget }) {
  const lines = w.lines ?? []
  const check = w.k === 'check_browser'
  const sep = w.csep || '\t'
  const cols = w.cols ?? []
  return (
    <>
      <div className="m-browser" style={{ fontSize: w.ts || 12 }}>
        {lines.map((line, i) => {
          if (line.v === false) return null
          const cells = line.t.split(sep)
          return (
            <div
              key={i}
              className={'m-bline' + (line.s ? ' sel' : '')}
              onClick={(e) => check
                ? sendMirror({ op: 'check', id: w.id, line: i + 1, v: line.c ? 0 : 1 })
                : sendMirror({ op: 'browser', id: w.id, line: i + 1, clicks: 1, mods: modsOf(e) })}
              onDoubleClick={(e) => !check && sendMirror({ op: 'browser', id: w.id, line: i + 1, clicks: 2, mods: modsOf(e) })}
            >
              {check && (
                <span
                  className={'m-checkbox' + (line.c ? ' on' : '')}
                />
              )}
              {cells.map((c, ci) => {
                const cell = browserCell(c)
                const width = ci < cols.length ? cols[ci] : undefined
                return (
                  <span
                    key={ci}
                    className="m-bcell"
                    style={{
                      width,
                      flex: width ? 'none' : 1,
                      fontWeight: cell.bold ? 600 : undefined,
                      fontStyle: cell.italic ? 'italic' : undefined,
                      textAlign: cell.center ? 'center' : cell.right ? 'right' : undefined,
                    }}
                  >
                    {displayBrowserCell(cell.text)}
                  </span>
                )
              })}
            </div>
          )
        })}
      </div>
      {w.label && !insideLabel(w) && <OutsideLabel w={w} />}
    </>
  )
}

export function TreeEyeIcon({ hidden }: { hidden: boolean }) {
  return (
    <svg className="m-tree-eye-icon" viewBox="0 0 20 20" aria-hidden="true">
      {hidden ? <><path d="M3.2 3.2 16.8 16.8" /><path d="M7.7 5.1A8.8 8.8 0 0 1 10 4.8c4.8 0 7.7 5.2 7.7 5.2a13.6 13.6 0 0 1-2.5 3.2M5.1 7.7C3.8 8.8 2.3 10 2.3 10s2.9 5.2 7.7 5.2c.9 0 1.7-.2 2.5-.5" /></> : <><path d="M2.3 10S5.2 4.8 10 4.8 17.7 10 17.7 10 14.8 15.2 10 15.2 2.3 10 2.3 10Z" /><circle cx="10" cy="10" r="2.2" /></>}
    </svg>
  )
}

export function TreeDisplayIcon({ mode }: { mode: number }) {
  const icon = mode === 1 ? 'wire' : mode === 2 ? 'shade' : mode === 3 ? 'hidden' : mode === 4 ? 'none' : 'mesh'
  return <span className={`m-tree-display-icon m-tree-display-${icon}`} aria-hidden="true" />
}

export function TreeBody({ w }: { w: MWidget }) {
  const { win, toWin, geomBrowser } = useContext(WindowContext)
  const projected = geomBrowser?.tree === w.id ? geomBrowser : undefined
  const treeWidth = projected?.width ?? w.w
  // The browser tree is displayed wider and farther left than its native hit area.
  const treePoint = (cx: number, cy: number): [number, number] => {
    const [x, y] = toWin(cx, cy)
    return [projected ? Math.max(w.x + 1, Math.min(w.x + w.w - 17, x + projected.offsetX)) : x, y]
  }
  const items = (w.items ?? []) as TreeItem[]
  const down = useRef<{ time: number; row?: string }>({ time: -Infinity })
  const browser = useMirror(s => s.windows[win]?.role === 'browser')
  const [menu, setMenu] = useState<GeomMenuAnchor | null>(null)
  const menuOrigin = useRef<HTMLElement | null>(null)
  const menuRequest = useRef(0)
  const closeMenu = useCallback((restoreFocus = true) => {
    menuRequest.current++
    if (restoreFocus) menuOrigin.current?.focus({ preventScroll: true })
    menuOrigin.current = null
    setMenu(null)
  }, [])
  const openMenu = (origin: HTMLElement, x: number, y: number, row?: TreeItem) => {
    if (!geomCommandsAvailable()) return
    const serial = ++menuRequest.current
    menuOrigin.current = origin
    if (!row?.ref || row.d === 0) {
      setMenu({ origin, x, y, title: t('geomBrowser.tree') })
      return
    }
    const ref = row.ref
    void useStore.getState().run(async () => {
      const model = await api.model()
      if (serial !== menuRequest.current || !origin.isConnected || !geomCommandsAvailable()) return
      if (!model.geoms.some(g => g.id === ref)) return
      const ids = model.active.includes(ref) ? model.active : [ref]
      const target = geomTarget(model, ids)
      if (!sameSelection(ids, model.active)) await api.pick(ref)
      const current = await api.model()
      if (serial !== menuRequest.current || !origin.isConnected || !geomCommandsAvailable()) return
      if (!targetMatches(current, target)) throw Error(t('geomBrowser.targetChanged'))
      setMenu({ origin, x, y, title: ids.length === 1 ? row.label : t('geomBrowser.selected', { count: ids.length }), target })
    })
  }
  const showAt = (origin: HTMLElement, row?: TreeItem) => {
    const rect = origin.getBoundingClientRect()
    openMenu(origin, rect.right, rect.bottom, row)
  }
  const mouse = (kind: string, e: React.PointerEvent | React.MouseEvent, clicks = 0) => {
    // Use the FLTK hit rectangle's center for the whole visible twist control.
    // Rounding scaled window coordinates at its right/bottom edge can otherwise
    // put a real click just outside FLTK's integer hit rectangle.
    const twist = (e.target as HTMLElement).closest('.m-twist')
    const rect = twist?.getBoundingClientRect()
    const [x, y] = treePoint(rect ? (rect.left + rect.right) / 2 : e.clientX, rect ? (rect.top + rect.bottom) / 2 : e.clientY)
    const row = projected && !twist ? items.find(it => String(it.n) === (e.target as Element).closest<HTMLElement>('[data-tree-row]')?.dataset.treeRow) : undefined
    sendMirror({ op: 'mouse', win, kind, x: row ? row.lx + 2 : x, y, b: 1, mods: modsOf(e), clicks })
  }
  return (
    <div
      className={'m-tree' + (browser ? ' geom-tree' : '')}
      tabIndex={browser ? 0 : undefined}
      aria-label={browser ? t('geomBrowser.tree') : undefined}
      onContextMenu={browser ? e => {
        if ((e.target as Element).closest('[data-geom-menu]')) return
        e.preventDefault()
        const el = (e.target as Element).closest<HTMLElement>('[data-tree-row]')
        openMenu(el ?? e.currentTarget, e.clientX, e.clientY, items.find(it => String(it.n) === el?.dataset.treeRow))
      } : undefined}
      onKeyDown={browser ? e => {
        if ((e.target as Element).closest('[data-geom-menu]')) return
        if (e.key === 'ContextMenu' || (e.shiftKey && e.key === 'F10')) {
          e.preventDefault()
          e.stopPropagation()
          const el = (e.target as Element).closest<HTMLElement>('[data-tree-row]') ?? e.currentTarget.querySelector<HTMLElement>('.m-titem.sel')
          showAt(el ?? e.currentTarget, items.find(it => String(it.n) === el?.dataset.treeRow))
        } else if (e.key === 'F2' && !e.ctrlKey && !e.metaKey && !e.altKey && !e.shiftKey) {
          e.preventDefault()
          e.stopPropagation()
          if (!e.repeat) dispatchGeomAction('rename')
        }
      } : undefined}
      onPointerDown={(e) => {
        if (e.button !== 0 || (e.target as Element).closest('[data-icon], [data-geom-menu]')) return
        const element = (e.target as Element).closest<HTMLElement>('[data-tree-row]')
        const row = browser ? items.find(it => String(it.n) === element?.dataset.treeRow) : undefined
        const rowKey = row?.ref ?? (element?.dataset.treeRow ? `n:${element.dataset.treeRow}` : undefined)
        if (browser) {
          closeMenu(false)
          ;(element ?? e.currentTarget).focus({ preventScroll: true })
        }
        const now = performance.now()
        const clicks = rowKey !== undefined && now - down.current.time < 350 && down.current.row === rowKey ? 1 : 0
        down.current = { time: now, row: rowKey }
        mouse('push', e, clicks)
        mouse('release', e, clicks)
        // Sel All updates the vehicle and FLTK rows but not the native screen's cached selection.
        // Reassert a plain single pick when clicking an already-selected row in that batch.
        if (!clicks && !modsOf(e) && row?.ref && row.d > 0 && row.sel && items.filter(it => it.sel).length > 1) {
          void useStore.getState().run(() => api.pick(row.ref!))
        }
      }}
      onWheel={(e) => {
        if ((e.target as Element).closest('[data-geom-menu]')) return
        const [x, y] = treePoint(e.clientX, e.clientY)
        sendMirror({ op: 'mouse', win, kind: 'wheel', x, y, dy: Math.sign(e.deltaY) * 3 })
      }}
    >
      {items.map((it) => (
        <div
          key={it.ref || it.n}
          data-tree-row={it.n}
          data-depth={it.d}
          tabIndex={browser ? -1 : undefined}
          className={'m-titem' + (it.sel ? ' sel' : '')}
          style={{ left: it.x - w.x, top: it.y - w.y, width: Math.max(0, treeWidth - (it.x - w.x) - (projected ? 3 : 16)), height: it.h, opacity: it.act ? 1 : 0.5, zIndex: it.collapsexy ? 1 : undefined }}
        >
          {it.kids > 0 && it.collapsexy && (projected ? (
            <button type="button" className="geom-branch" data-icon="branch" disabled={!it.act}
              style={{ left: 0, width: Math.min(16, it.lx - it.x) }} aria-expanded={it.open}
              aria-label={t(it.open ? 'geomBrowser.collapseBranch' : 'geomBrowser.expandBranch', { name: it.label })}
              title={t(it.open ? 'geomBrowser.collapseBranch' : 'geomBrowser.expandBranch', { name: it.label })}
              onClick={() => nativeTreeItemClick(w, it, 'branch')}>
              <svg width="12" height="12" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d={it.open ? 'm3 4.5 3 3 3-3' : 'm4.5 3 3 3-3 3'} />
              </svg>
            </button>
          ) : (
            <span
              className="m-twist"
              data-open={it.open ? '1' : '0'}
              style={{ left: it.collapsexy[0] - it.x, top: it.collapsexy[1] - it.y, width: it.collapsexy[2], height: it.collapsexy[3] }}
            >
              <svg width="10" height="10" viewBox="0 0 12 12" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d={it.open ? 'm3 4.5 3 3 3-3' : 'm4.5 3 3 3-3 3'} />
              </svg>
            </span>
          ))}
          {it.showxy && (projected ? (
            <button type="button" data-icon="visibility" className={'m-ticon' + (it.show ? '' : ' off')}
              disabled={!it.act} style={{ width: 16 }}
              aria-label={t(it.show ? 'geomBrowser.hideRow' : 'geomBrowser.showRow', { name: it.label })}
              title={t(it.show ? 'geomBrowser.hideRow' : 'geomBrowser.showRow', { name: it.label })}
              onClick={() => sendMirror({ op: 'tree_icon', id: w.id, item: it.n, icon: 1 })}>
              <TreeEyeIcon hidden={!it.show} />
            </button>
          ) : (
            <span
              data-icon="1"
              className={'m-ticon' + (it.show ? '' : ' off')}
              style={{ left: it.showxy[0] - it.x, width: it.showxy[2] || 14 }}
              onPointerDown={(e) => {
                e.stopPropagation()
                sendMirror({ op: 'tree_icon', id: w.id, item: it.n, icon: 1 })
              }}
            >
              <TreeEyeIcon hidden={!it.show} />
            </span>
          ))}
          {browser && it.ref && (
            <button type="button" data-icon="more" className="geom-row-more" aria-haspopup="menu"
              aria-label={t('geomBrowser.more', { name: it.label })} title={t('geomBrowser.more', { name: it.label })}
              onClick={e => showAt(e.currentTarget, it)}>⋯</button>
          )}
          {it.surfxy && !browser && (
            <span
              data-icon="1"
              className="m-ticon"
              style={{ left: it.surfxy[0] - it.x, width: it.surfxy[2] || 14 }}
              onPointerDown={(e) => {
                e.stopPropagation()
                sendMirror({ op: 'tree_icon', id: w.id, item: it.n, icon: 2 })
              }}
            >
              <TreeDisplayIcon mode={it.surf ?? 0} />
            </span>
          )}
          <span
            className="m-tlabel"
            style={{ left: it.lx - it.x, maxWidth: !projected && it.showxy ? Math.max(0, it.showxy[0] - it.lx - 2) : undefined }}
          >
            {it.label}
          </span>
        </div>
      ))}
      {menu && <GeomContextMenu anchor={menu} close={closeMenu} />}
    </div>
  )
}
