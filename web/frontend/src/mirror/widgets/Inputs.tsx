import { useEffect,useRef,useState } from 'react'
import { sendMirror } from '../store'
import type { MWidget } from '../types'
import { InnerLabel,OutsideLabel,useThrottledSet } from './shared'

export function InputBody({ w }: { w: MWidget }) {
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

export function SliderBody({ w }: { w: MWidget }) {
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

export function CounterBody({ w }: { w: MWidget }) {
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

export function TextBody({ w }: { w: MWidget }) {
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

export function ProgressBody({ w }: { w: MWidget }) {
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
