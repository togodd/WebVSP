/**
 * Native FLTK Inspector Host:
 * Mounts the active REAL OpenVSP FLTK <MirrorWindow /> at 1:1 native scale (never CSS-scaled!),
 * synchronizing resizable FLTK windows via ResizeObserver while respecting minimum native width.
 * Window tabs, close, undock, and side-by-side AI split are unified in StudioShell's single tab strip.
 */
import { useEffect, useRef } from 'react'
import { Button } from '../../design-system/primitives'
import { useT } from '../../i18n'
import { geomBrowserLayout, nativeTreeItemClick } from '../../mirror/geomBrowserActions'
import { sendMirror } from '../../mirror/store'
import type { MWindow, TreeItem } from '../../mirror/types'
import { MirrorWindow } from '../../mirror/Window'
import { useLayoutStore } from '../../shell/layoutStore'
import './inspector.css'

const nativeSize = (win: MWindow) => ({ w: win.dw ?? win.w, h: win.dh ?? win.h })

/** Open OpenVSP's native VSP_VEH_SCREEN by clicking the Vehicle root node (d === 0) in headless GeomBrowser. */
function openVehicleScreen(): boolean {
  const tree = geomBrowserLayout()?.tree
  if (!tree) return false
  const items = (tree.items ?? []) as TreeItem[]
  const rootRow = items.find((it) => it.d === 0)
  if (!rootRow) return false
  nativeTreeItemClick(tree, rootRow, 'label', 0)
  return true
}

function NativeMirrorSurface({ win }: { win: MWindow }) {
  const ref = useRef<HTMLDivElement>(null)
  const { w: nativeWidth, h: nativeHeight } = nativeSize(win)
  const { id, w, h, rs, closing } = win

  useEffect(() => {
    const el = ref.current
    if (!el || closing || !rs) return
    let timer: ReturnType<typeof setTimeout>
    const observer = new ResizeObserver(([entry]) => {
      clearTimeout(timer)
      const availW = Math.floor(entry.contentRect.width)
      const width = Math.max(nativeWidth, availW)
      const height = nativeHeight
      if (width !== w || height !== h) {
        timer = setTimeout(() => sendMirror({ op: 'resize', win: id, w: width, h: height }), 60)
      }
    })
    observer.observe(el)
    return () => {
      observer.disconnect()
      clearTimeout(timer)
    }
  }, [id, w, h, rs, closing, nativeWidth, nativeHeight])

  return (
    <div ref={ref} className="studio-fltk-host right-geometry-native" tabIndex={0}>
      <MirrorWindow win={win} scale={1} />
    </div>
  )
}

export function FltkInspectorHost({ windows }: { windows: MWindow[] }) {
  const t = useT()
  const activeDockedWinId = useLayoutStore((s) => s.activeDockedWinId)

  const primary =
    (activeDockedWinId !== null ? windows.find((w) => w.id === activeDockedWinId) : undefined) ??
    windows[windows.length - 1]

  return (
    <div className="fltk-inspector" data-testid="fltk-inspector">
      {primary ? (
        <div className="fltk-inspector-scroll">
          <NativeMirrorSurface key={primary.id} win={primary} />
        </div>
      ) : (
        <div className="fltk-inspector-scroll">
          <div className="fltk-inspector-empty">
            <div>{t('inspector.emptyHint')}</div>
            <div style={{ marginTop: 12 }}>
              <Button variant="subtle" size="xs" onClick={() => openVehicleScreen()}>
                {t('inspector.openVehicleSettings')}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
