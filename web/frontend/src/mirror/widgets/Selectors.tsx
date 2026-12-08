import { useEffect,useRef,useState } from 'react'
import { displayLabel,useLocale } from '../../i18n'
import { ALIGN,boxStyle,BUTTON_TYPE,isGray } from '../fltk'
import { sendMirror } from '../store'
import type { MenuItem,MWidget } from '../types'
import { InnerLabel, OutsideLabel } from './shared'
import { fontStyle, insideLabel } from './widgetUtils'

export function ButtonBody({ w }: { w: MWidget }) {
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

export function LightBody({ w }: { w: MWidget }) {
  return (
    <button className={'m-btn m-light-btn' + (w.v ? ' on' : '')} onClick={() => sendMirror({ op: 'click', id: w.id })}>
      <span className={'m-led' + (w.v ? ' on' : '')} />
      <InnerLabel w={{ ...w, align: (w.align & ~15) | ALIGN.LEFT | ALIGN.INSIDE }} />
    </button>
  )
}

export function CheckBody({ w }: { w: MWidget }) {
  return (
    <label className="m-check" onClick={(e) => (e.preventDefault(), sendMirror({ op: 'click', id: w.id }))}>
      <span className={(w.k === 'round' ? 'm-radio' : 'm-checkbox') + (w.v ? ' on' : '')} />
      <span style={fontStyle(w)}>{displayLabel(w.label)}</span>
    </label>
  )
}

function visibleItems(w: MWidget) {
  return ((w.items ?? []) as MenuItem[]).filter((i) => i.d === 0 && !(i.flags & 0x10))
}

export function ChoiceBody({ w }: { w: MWidget }) {
  useLocale((s) => s.locale)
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
            {displayLabel(it.label)}
          </option>
        ))}
      </select>
      {w.label && <OutsideLabel w={w} />}
    </>
  )
}

export function MenuButtonBody({ w }: { w: MWidget }) {
  useLocale((s) => s.locale)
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
              {displayLabel(it.label)}
            </button>
          ))}
        </div>
      )}
    </>
  )
}

export function InputChoiceBody({ w }: { w: MWidget }) {
  useLocale((s) => s.locale)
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
              {displayLabel(it.label)}
            </option>
          ))}
        </select>
      </div>
      {w.label && <OutsideLabel w={w} />}
    </>
  )
}
