/**
 * Native FLTK Inspector Host:
 * Mounts the REAL OpenVSP FLTK <MirrorWindow /> at 1:1 native scale (never CSS-scaled!),
 * synchronizing resizable FLTK windows with ResizeObserver while respecting minimum native width.
 * GeomBrowser is superseded by the Left Structure tree (its headless FLTK handle stays active
 * in useMirror for native commands).
 */
import { useEffect, useRef } from 'react'
import { Button } from '../../design-system/primitives'
import { displayLabel, useLocale } from '../../i18n'
import { geomBrowserLayout, nativeTreeItemClick } from '../../mirror/geomBrowserActions'
import { sendMirror } from '../../mirror/store'
import type { MWindow, TreeItem } from '../../mirror/types'
import { MirrorWindow } from '../../mirror/Window'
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

export function FltkInspectorHost({ editor }: { editor?: MWindow }) {
  const zh = useLocale((s) => s.locale === 'zh')

  return (
    <div className="fltk-inspector" data-testid="fltk-inspector">
      <div className="fltk-inspector-bar">
        <span className="fltk-inspector-title">
          {editor
            ? displayLabel(editor.title || editor.screen)
            : zh
              ? '参数面板'
              : 'Parameters'}
        </span>
      </div>

      <div className="fltk-inspector-scroll">
        {editor ? (
          <NativeMirrorSurface key={editor.id} win={editor} />
        ) : (
          <div className="fltk-inspector-empty">
            <div>
              {zh
                ? '在左侧「结构」树或 3D 视口中点击任意部件，即可编辑 OpenVSP 原生参数。'
                : 'Select any component in the Structure tree or 3D viewport to edit its OpenVSP parameters.'}
            </div>
            <div style={{ marginTop: 12 }}>
              <Button variant="subtle" size="xs" onClick={() => openVehicleScreen()}>
                {zh ? '打开整机参数 (Vehicle)' : 'Open Vehicle Settings'}
              </Button>
            </div>
          </div>
        )}
      </div>
    </div>
  )
}
