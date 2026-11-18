import { createContext, useCallback, useContext, useEffect, useRef, useState, type CSSProperties, type ReactNode } from 'react'
import { api } from '../api/client'
import { useStore } from '../store'
import { GeomContextMenu, type GeomMenuAnchor } from './GeomContextMenu'
import { dispatchGeomAction, geomCommandsAvailable, geomTarget, nativeTreeItemClick, sameSelection, targetMatches } from './geomBrowserActions'
import { displayLabel, displayMessage, t, useLocale } from '../i18n'
import { ALIGN, BUTTON_TYPE, boxStyle, browserCell, isGray, labelText, modsOf, parseSymbol } from './fltk'
import { GlBody, ImageBody } from './Custom'
import { childKey, sendMirror, useMirror } from './store'
import type { MenuItem, MWidget, TreeItem } from './types'

/** Window being rendered: its id, and a function mapping client coords to FLTK window coords. */
export interface WinCtx {
  win: number
  geomBrowser?: { tree: number; middle: number; left: number; right: number; width: number; offsetX: number }
  toWin: (clientX: number, clientY: number) => [number, number]
}
export const WindowContext = createContext<WinCtx>({ win: 0, toWin: () => [0, 0] })

const NO_CHILDREN: number[] = []

function useChildren(win: number, parent: number) {
  return useMirror((s) => s.children[childKey(win, parent)] ?? NO_CHILDREN)
}

export function Children({ win, parent, px, py }: { win: number; parent: number; px: number; py: number }) {
  const ids = useChildren(win, parent)
  return (
    <>
      {ids.map((id) => (
        <WidgetView key={id} id={id} px={px} py={py} />
      ))}
    </>
  )
}

/** Sends values with at most one request in flight per widget, keeping only the newest. */
function useThrottledSet(id: number) {
  const pending = useRef<string | null>(null)
  const timer = useRef<number | null>(null)
  return (v: string) => {
    pending.current = v
    if (timer.current !== null) return
    sendMirror({ op: 'set', id, v })
    pending.current = null
    timer.current = window.setTimeout(function flush() {
      timer.current = null
      if (pending.current !== null) {
        const p = pending.current
        pending.current = null
        sendMirror({ op: 'set', id, v: p })
        timer.current = window.setTimeout(flush, 40)
      }
    }, 40)
  }
}

function fontStyle(w: MWidget): CSSProperties {
  return {
    fontSize: Math.max(9, w.ls || 12),
    fontWeight: w.lf % 2 === 1 ? 600 : 400,
    fontStyle: w.lf % 4 >= 2 ? 'italic' : undefined,
  }
}

function tipOf(w: MWidget) {
  const parts = [w.tip, w.desc, w.parm].filter(Boolean) as string[]
  if (!parts.length) return undefined
  // Single-word tips (parm names) translate; sentences fall back to English.
  return parts.map((p) => displayMessage(p)).join('\n')
}

/** Label drawn outside a widget per its FLTK align bits (inputs, sliders, choices, groups). */
function OutsideLabel({ w }: { w: MWidget }) {
  const text = displayLabel(w.label)
  if (!text) return null
  const a = w.align
  const fs = fontStyle(w)
  const style: CSSProperties = { position: 'absolute', whiteSpace: 'nowrap', color: 'var(--fg-1)', ...fs, lineHeight: '1.2' }
  if (a & ALIGN.TOP) {
    Object.assign(style, { bottom: '100%', left: a & ALIGN.LEFT ? 0 : undefined, right: a & ALIGN.RIGHT ? 0 : undefined })
    if (!(a & (ALIGN.LEFT | ALIGN.RIGHT))) Object.assign(style, { left: '50%', transform: 'translateX(-50%)' })
  } else if (a & ALIGN.BOTTOM) {
    Object.assign(style, { top: '100%', left: a & ALIGN.LEFT ? 0 : undefined, right: a & ALIGN.RIGHT ? 0 : undefined })
    if (!(a & (ALIGN.LEFT | ALIGN.RIGHT))) Object.assign(style, { left: '50%', transform: 'translateX(-50%)' })
  } else if (a & ALIGN.RIGHT) {
    Object.assign(style, { left: '100%', top: '50%', transform: 'translateY(-50%)', paddingLeft: 3 })
  } else {
    Object.assign(style, { right: '100%', top: '50%', transform: 'translateY(-50%)', paddingRight: 3 })
  }
  return <span style={style}>{text}</span>
}

function insideLabel(w: MWidget) {
  return (w.align & ALIGN.INSIDE) !== 0 || (w.align & 15) === 0
}

/** A label's content: text, or an FLTK symbol drawn rotated/flipped like FLTK does. */
function LabelContent({ label }: { label?: string }) {
  const sym = parseSymbol(label)
  if (!sym) return <>{displayLabel(label)}</>
  const scale = `${sym.flipX ? -1 : 1}, ${sym.flipY ? -1 : 1}`
  return (
    <span className="m-sym" style={{ transform: `rotate(${sym.rotate}deg) scale(${scale})` }}>
      {sym.glyph}
    </span>
  )
}

/** Inline label for widgets that draw their label inside (buttons, boxes). */
function InnerLabel({ w, children }: { w: MWidget; children?: ReactNode }) {
  const a = w.align
  const justify = a & ALIGN.LEFT ? 'flex-start' : a & ALIGN.RIGHT ? 'flex-end' : 'center'
  const alignItems = a & ALIGN.TOP ? 'flex-start' : a & ALIGN.BOTTOM ? 'flex-end' : 'center'
  return (
    <span
      className="m-inner"
      style={{ justifyContent: justify, alignItems, whiteSpace: a & ALIGN.WRAP ? 'normal' : 'nowrap', ...fontStyle(w) }}
    >
      {children ?? <LabelContent label={w.label} />}
    </span>
  )
}

export function WidgetView({ id, px, py }: { id: number; px: number; py: number }) {
  useLocale((s) => s.locale)
  const w = useMirror((s) => s.widgets[id])
  const { geomBrowser } = useContext(WindowContext)
  if (!w || !w.vis || id === geomBrowser?.left || id === geomBrowser?.right) return null
  const style: CSSProperties = { left: w.x - px, top: w.y - py, width: w.w, height: w.h }
  if (geomBrowser && id === geomBrowser.middle) { style.left = 6; style.width = geomBrowser.width }
  if (geomBrowser && id === geomBrowser.tree) style.width = geomBrowser.width
  if (geomBrowser && w.tree_edit && w.p === geomBrowser.middle) style.maxWidth = Math.max(0, geomBrowser.width - (w.x - px) - 42)
  const cls = 'm-w m-' + w.k + (w.tree_edit ? ' m-tree-edit-wrapper' : '') + (w.act ? '' : ' m-inactive')
  return (
    <div className={cls} style={style} title={tipOf(w)} data-id={w.id}>
      <Body w={w} />
    </div>
  )
}

function Body({ w }: { w: MWidget }) {
  switch (w.k) {
    case 'group':
    case 'subwindow':
      return <GroupBody w={w} />
    case 'tabs':
      return <TabsBody w={w} />
    case 'scroll':
      return <ScrollBody w={w} />
    case 'box':
      return <BoxBody w={w} />
    case 'button':
    case 'repeat':
      return <ButtonBody w={w} />
    case 'light':
      return <LightBody w={w} />
    case 'check':
    case 'round':
      return <CheckBody w={w} />
    case 'input':
    case 'output':
      return <InputBody w={w} />
    case 'slider':
    case 'value_slider':
    case 'scrollbar':
      return <SliderBody w={w} />
    case 'counter':
      return <CounterBody w={w} />
    case 'choice':
      return <ChoiceBody w={w} />
    case 'menubutton':
      return <MenuButtonBody w={w} />
    case 'input_choice':
      return <InputChoiceBody w={w} />
    case 'browser':
    case 'check_browser':
      return <BrowserBody w={w} />
    case 'tree':
      return <TreeBody w={w} />
    case 'text_display':
    case 'text_editor':
    case 'terminal':
      return <TextBody w={w} />
    case 'progress':
      return <ProgressBody w={w} />
    case 'menubar':
      return null // drawn by the app's top bar
    case 'gl':
      return <GlBody w={w} />
    case 'canvas':
    case 'table':
      return <ImageBody w={w} />
    default:
      return <GroupBody w={w} />
  }
}

function BoxFill({ w }: { w: MWidget }) {
  const kind = boxStyle(w.box)
  if (kind === 'none') return null
  // Unlabelled colored boxes show data (a geom's color, a swatch); labelled ones are
  // section headers and take the gray theme.
  const swatch = !w.label && !isGray(w.col)
  const header = !!w.label && !isGray(w.col)
  return (
    <div
      className={'m-box m-box-' + kind + (header ? ' m-box-header' : '')}
      style={swatch ? { background: w.col, borderColor: 'transparent' } : undefined}
    />
  )
}

function GroupBody({ w }: { w: MWidget }) {
  const parentIsTabs = useMirror((s) => s.widgets[w.p]?.k === 'tabs')
  return (
    <>
      <BoxFill w={w} />
      {!parentIsTabs && w.label && !insideLabel(w) && <OutsideLabel w={w} />}
      <Children win={w.win} parent={w.id} px={w.x} py={w.y} />
    </>
  )
}

function ScrollBody({ w }: { w: MWidget }) {
  const { win, toWin } = useContext(WindowContext)
  return (
    <div
      className="m-clip"
      onWheel={(e) => {
        const [x, y] = toWin(e.clientX, e.clientY)
        sendMirror({ op: 'mouse', win, kind: 'wheel', x, y, dy: Math.sign(e.deltaY) * 3 })
      }}
    >
      <BoxFill w={w} />
      <Children win={w.win} parent={w.id} px={w.x} py={w.y} />
    </div>
  )
}

function BoxBody({ w }: { w: MWidget }) {
  return (
    <>
      <BoxFill w={w} />
      {w.label && (insideLabel(w) ? <InnerLabel w={w} /> : <OutsideLabel w={w} />)}
    </>
  )
}

function TabsBody({ w }: { w: MWidget }) {
  const ids = useChildren(w.win, w.id)
  const widgets = useMirror((s) => s.widgets)
  const kids = ids.map((id) => widgets[id]).filter(Boolean)
  const headerH = kids.length ? Math.max(18, Math.min(...kids.map((k) => k.y)) - w.y) : 24
  return (
    <>
      <div className="m-tabbar" style={{ height: headerH }}>
        {kids.map((k) => (
          <button
            key={k.id}
            className={'m-tab' + (k.id === w.v ? ' on' : '')}
            style={{ fontWeight: fontStyle(k).fontWeight }}
            onClick={() => sendMirror({ op: 'tab', id: w.id, child: k.id })}
          >
            {displayLabel(k.label)}
          </button>
        ))}
      </div>
      <div className="m-tabpage" style={{ top: headerH }} />
      <Children win={w.win} parent={w.id} px={w.x} py={w.y} />
    </>
  )
}

function ButtonBody({ w }: { w: MWidget }) {
  const repeatTimer = useRef<number | null>(null)
  const stopRepeat = () => {
    if (repeatTimer.current !== null) window.clearTimeout(repeatTimer.current)
    repeatTimer.current = null
  }
  useEffect(() => stopRepeat, [])
  const pressed = w.type !== BUTTON_TYPE.NORMAL && w.v === 1
  const swatch = !w.label && !isGray(w.col)
  const frameless = boxStyle(w.box) === 'none'
  const cls = 'm-btn' + (pressed ? ' on' : '') + (frameless ? ' bare' : '')
  if (w.k === 'repeat') {
    return (
      <button
        className={cls}
        onPointerDown={() => {
          sendMirror({ op: 'click', id: w.id })
          const tick = (delay: number) => {
            repeatTimer.current = window.setTimeout(() => {
              sendMirror({ op: 'click', id: w.id })
              tick(80)
            }, delay)
          }
          tick(400)
        }}
        onPointerUp={stopRepeat}
        onPointerLeave={stopRepeat}
      >
        <InnerLabel w={w} />
      </button>
    )
  }
  return (
    <button className={cls} style={swatch ? { background: w.col } : undefined} onClick={() => sendMirror({ op: 'click', id: w.id })}>
      {w.label && insideLabel(w) && <InnerLabel w={w} />}
      {w.label && !insideLabel(w) && <OutsideLabel w={w} />}
    </button>
  )
}

function LightBody({ w }: { w: MWidget }) {
  return (
    <button className={'m-btn m-light-btn' + (w.v ? ' on' : '')} onClick={() => sendMirror({ op: 'click', id: w.id })}>
      <span className={'m-led' + (w.v ? ' on' : '')} />
      <InnerLabel w={{ ...w, align: (w.align & ~15) | ALIGN.LEFT | ALIGN.INSIDE }} />
    </button>
  )
}

function CheckBody({ w }: { w: MWidget }) {
  return (
    <label className="m-check" onClick={(e) => (e.preventDefault(), sendMirror({ op: 'click', id: w.id }))}>
      <span className={(w.k === 'round' ? 'm-radio' : 'm-checkbox') + (w.v ? ' on' : '')} />
      <span style={fontStyle(w)}>{displayLabel(w.label)}</span>
    </label>
  )
}

function InputBody({ w }: { w: MWidget }) {
  // A rename popup (the engine says which input it is) reads like the row's label and takes the
  // keyboard as it opens.
  const inTree = !!w.tree_edit
  const [text, setText] = useState<string | null>(null)
  // The typed text, read by the commit below: a ref, so a commit sends it exactly once.
  const pending = useRef<string | null>(null)
  const value = String(w.v ?? '')
  const readOnly = w.k === 'output' || w.ro
  const ref = useRef<HTMLInputElement>(null)
  // force: send the text even if unchanged, which is how the engine closes a rename popup
  // (its callback runs either way). Used when a press elsewhere ends the edit.
  const commit = (force = false) => {
    const v = pending.current
    pending.current = null
    setText(null)
    if (v !== null && (force || v !== value)) sendMirror({ op: 'set', id: w.id, v })
    else if (force && inTree) sendMirror({ op: 'set', id: w.id, v: value })
  }
  const latest = useRef(commit)
  latest.current = commit
  // A rename popup takes the keyboard as it opens (FLTK gives it focus too), so typing goes
  // straight into it. It unmounts while closed, so this runs again on each opening.
  useEffect(() => {
    if (inTree && ref.current) {
      ref.current.focus()
      ref.current.select()
    }
  }, [inTree])
  // FLTK moved keyboard focus here: follow it.
  useEffect(() => {
    if (w.focus && ref.current && document.activeElement !== ref.current) {
      ref.current.focus()
      ref.current.select()
    }
  }, [w.focus])
  // Commit before a press elsewhere reaches its widget: OpenVSP commits a rename when the
  // popup loses focus, and a tree click would otherwise select another item first.
  useEffect(() => {
    // A rename box is ended by pressing anywhere else. That press then only ends the edit: letting
    // it act too (a 3D pick, a button) can reach the engine before the text does and close the
    // popup first, losing the name.
    let swallowUntil = 0
    const swallow = (e: MouseEvent) => {
      if (performance.now() > swallowUntil) return
      swallowUntil = 0
      e.stopImmediatePropagation()
      e.preventDefault()
    }
    const onDown = (e: PointerEvent) => {
      if (e.target === ref.current) return
      if (inTree) {
        latest.current(true)
        swallowUntil = performance.now() + 700
      } else if (document.activeElement === ref.current) latest.current()
    }
    document.addEventListener('pointerdown', onDown, true)
    document.addEventListener('click', swallow, true)
    return () => {
      document.removeEventListener('pointerdown', onDown, true)
      document.removeEventListener('click', swallow, true)
    }
  }, [inTree])
  return (
    <>
      <input
        ref={ref}
        className={'m-input' + (inTree ? ' m-tree-edit' : '')}
        value={text ?? value}
        readOnly={readOnly}
        style={{ fontSize: w.ts || 12 }}
        onChange={(e) => {
          pending.current = e.target.value
          setText(e.target.value)
        }}
        onBlur={() => commit()}
        onKeyDown={(e) => {
          if (e.key === 'Enter') {
            commit()
            e.currentTarget.blur()
          }
          if (e.key === 'Escape') {
            // Cancel: send the value OpenVSP already has, so its popup closes without a change,
            // and the blur that follows must not send the typed text.
            pending.current = null
            setText(null)
            sendMirror({ op: 'set', id: w.id, v: value })
            e.currentTarget.blur()
          }
          e.stopPropagation()
        }}
      />
      {w.label && <OutsideLabel w={w} />}
    </>
  )
}

function SliderBody({ w }: { w: MWidget }) {
  const set = useThrottledSet(w.id)
  const [drag, setDrag] = useState<number | null>(null)
  const ref = useRef<HTMLDivElement>(null)
  const min = w.min ?? 0
  const max = w.max ?? 1
  const v = drag ?? Number(w.v ?? 0)
  const horizontal = w.k === 'scrollbar' ? (w.type ?? 0) % 2 === 1 : (w.type ?? 1) % 2 === 1
  const span = max - min || 1
  const frac = Math.min(1, Math.max(0, (v - min) / span))
  const thumbFrac = w.k === 'scrollbar' ? Math.max(0.06, Math.min(1, w.ss ?? 0.1)) : 0
  const valueText = w.k === 'value_slider' ? Number(v.toPrecision(6)).toString() : null

  const fromPointer = (clientX: number, clientY: number) => {
    const r = ref.current!.getBoundingClientRect()
    const t = horizontal ? (clientX - r.left) / r.width : (clientY - r.top) / r.height
    const f = thumbFrac ? (t - thumbFrac / 2) / (1 - thumbFrac) : t
    let nv = min + Math.min(1, Math.max(0, f)) * span
    const step = w.step ?? 0
    if (step > 0) nv = min + Math.round((nv - min) / step) * step
    return nv
  }

  const pos = thumbFrac ? frac * (1 - thumbFrac) : frac
  return (
    <>
      <div
        ref={ref}
        className={'m-slider' + (horizontal ? ' h' : ' v') + (w.k === 'scrollbar' ? ' sb' : '')}
        style={valueText !== null ? (horizontal ? { left: 44 } : { top: 20 }) : undefined}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture(e.pointerId)
          const nv = fromPointer(e.clientX, e.clientY)
          setDrag(nv)
          set(String(nv))
        }}
        onPointerMove={(e) => {
          if (drag === null) return
          const nv = fromPointer(e.clientX, e.clientY)
          setDrag(nv)
          set(String(nv))
        }}
        onPointerUp={() => setDrag(null)}
        onWheel={(e) => {
          if (w.k !== 'scrollbar') return
          const step = (w.step || 1) * 3 * Math.sign(e.deltaY)
          set(String(Math.min(Math.max(v + step, Math.min(min, max)), Math.max(min, max))))
        }}
      >
        <div className="m-track" />
        {horizontal ? (
          <div className="m-thumb" style={thumbFrac ? { left: `${pos * 100}%`, width: `${thumbFrac * 100}%` } : { left: `calc(${pos * 100}% - 4px)` }} />
        ) : (
          <div className="m-thumb" style={thumbFrac ? { top: `${pos * 100}%`, height: `${thumbFrac * 100}%` } : { top: `calc(${pos * 100}% - 4px)` }} />
        )}
      </div>
      {valueText !== null && <span className="m-vs-text">{valueText}</span>}
      {w.label && <OutsideLabel w={w} />}
    </>
  )
}

function CounterBody({ w }: { w: MWidget }) {
  const v = Number(w.v ?? 0)
  const step = w.step || 1
  const lo = Math.min(w.min ?? -Infinity, w.max ?? Infinity)
  const hi = Math.max(w.min ?? -Infinity, w.max ?? Infinity)
  const bounded = (w.min ?? 0) !== (w.max ?? 0)
  const set = (nv: number) => sendMirror({ op: 'set', id: w.id, v: String(bounded ? Math.min(hi, Math.max(lo, nv)) : nv) })
  const simple = w.type === 1
  return (
    <>
      <div className="m-counter">
        {!simple && <button onClick={() => set(v - step * 10)}>«</button>}
        <button onClick={() => set(v - step)}>‹</button>
        <span>{Number(v.toPrecision(6))}</span>
        <button onClick={() => set(v + step)}>›</button>
        {!simple && <button onClick={() => set(v + step * 10)}>»</button>}
      </div>
      {w.label && <OutsideLabel w={w} />}
    </>
  )
}

function visibleItems(w: MWidget) {
  return ((w.items ?? []) as MenuItem[]).filter((i) => i.d === 0 && !(i.flags & 0x10))
}

function ChoiceBody({ w }: { w: MWidget }) {
  const items = visibleItems(w)
  return (
    <>
      <select
        className="m-select"
        value={String(w.v ?? -1)}
        style={{ fontSize: w.ts || 12 }}
        onChange={(e) => sendMirror({ op: 'pick', id: w.id, i: Number(e.target.value) })}
      >
        {w.v === -1 && <option value="-1" />}
        {items.map((it) => (
          <option key={it.i} value={it.i} disabled={(it.flags & 1) !== 0}>
            {labelText(it.label)}
          </option>
        ))}
      </select>
      {w.label && <OutsideLabel w={w} />}
    </>
  )
}

function MenuButtonBody({ w }: { w: MWidget }) {
  const [open, setOpen] = useState(false)
  const items = visibleItems(w)
  return (
    <>
      <button className="m-btn" onClick={() => setOpen(!open)}>
        <InnerLabel w={w}>
          {displayLabel(w.label)} <span style={{ marginLeft: 4, opacity: 0.6 }}>▾</span>
        </InnerLabel>
      </button>
      {open && (
        <div className="m-popup" onMouseLeave={() => setOpen(false)}>
          {items.map((it) => (
            <button key={it.i} onClick={() => (setOpen(false), sendMirror({ op: 'pick', id: w.id, i: it.i }))}>
              {labelText(it.label)}
            </button>
          ))}
        </div>
      )}
    </>
  )
}

function InputChoiceBody({ w }: { w: MWidget }) {
  const items = visibleItems(w)
  const [text, setText] = useState<string | null>(null)
  const commit = () => {
    if (text !== null) sendMirror({ op: 'set', id: w.id, v: text })
    setText(null)
  }
  return (
    <>
      <div className="m-inputchoice">
        <input
          className="m-input"
          value={text ?? String(w.v ?? '')}
          onChange={(e) => setText(e.target.value)}
          onBlur={commit}
          onKeyDown={(e) => {
            if (e.key === 'Enter') commit()
            e.stopPropagation()
          }}
        />
        <select value="" onChange={(e) => sendMirror({ op: 'pick', id: w.id, i: Number(e.target.value) })}>
          <option value="" />
          {items.map((it) => (
            <option key={it.i} value={it.i}>
              {labelText(it.label)}
            </option>
          ))}
        </select>
      </div>
      {w.label && <OutsideLabel w={w} />}
    </>
  )
}

function BrowserBody({ w }: { w: MWidget }) {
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
                    {cell.text}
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

function TreeEyeIcon({ hidden }: { hidden: boolean }) {
  return (
    <svg className="m-tree-eye-icon" viewBox="0 0 20 20" aria-hidden="true">
      {hidden ? <><path d="M3.2 3.2 16.8 16.8" /><path d="M7.7 5.1A8.8 8.8 0 0 1 10 4.8c4.8 0 7.7 5.2 7.7 5.2a13.6 13.6 0 0 1-2.5 3.2M5.1 7.7C3.8 8.8 2.3 10 2.3 10s2.9 5.2 7.7 5.2c.9 0 1.7-.2 2.5-.5" /></> : <><path d="M2.3 10S5.2 4.8 10 4.8 17.7 10 17.7 10 14.8 15.2 10 15.2 2.3 10 2.3 10Z" /><circle cx="10" cy="10" r="2.2" /></>}
    </svg>
  )
}

function TreeDisplayIcon({ mode }: { mode: number }) {
  const icon = mode === 1 ? 'wire' : mode === 2 ? 'shade' : mode === 3 ? 'hidden' : mode === 4 ? 'none' : 'mesh'
  return <span className={`m-tree-display-icon m-tree-display-${icon}`} aria-hidden="true" />
}

function TreeBody({ w }: { w: MWidget }) {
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
        if (browser) {
          closeMenu(false)
          ;(element ?? e.currentTarget).focus({ preventScroll: true })
        }
        const now = performance.now()
        const clicks = now - down.current.time < 350 && down.current.row === row?.ref ? 1 : 0
        down.current = { time: now, row: row?.ref }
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
          data-tree-row={browser ? it.n : undefined}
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
            <span className="m-twist" style={{ left: it.collapsexy[0] - it.x, top: it.collapsexy[1] - it.y, width: it.collapsexy[2], height: it.collapsexy[3] }} />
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

function TextBody({ w }: { w: MWidget }) {
  const editable = w.k === 'text_editor'
  const [text, setText] = useState<string | null>(null)
  const ref = useRef<HTMLTextAreaElement>(null)
  useEffect(() => {
    // Keep logs scrolled to the end, like the FLTK consoles.
    if (!editable && ref.current) ref.current.scrollTop = ref.current.scrollHeight
  }, [w.v, editable])
  return (
    <textarea
      ref={ref}
      className="m-text"
      readOnly={!editable}
      value={text ?? String(w.v ?? '')}
      style={{ fontSize: w.ts || 12 }}
      onChange={(e) => setText(e.target.value)}
      onBlur={() => {
        if (text !== null) sendMirror({ op: 'text', id: w.id, v: text })
        setText(null)
      }}
      onKeyDown={(e) => e.stopPropagation()}
    />
  )
}

function ProgressBody({ w }: { w: MWidget }) {
  const min = w.min ?? 0
  const max = w.max ?? 100
  const frac = max > min ? (Number(w.v ?? 0) - min) / (max - min) : 0
  return (
    <div className="m-progress">
      <div style={{ width: `${Math.max(0, Math.min(1, frac)) * 100}%` }} />
      <InnerLabel w={w} />
    </div>
  )
}
