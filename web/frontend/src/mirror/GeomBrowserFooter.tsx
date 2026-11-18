import { useEffect, useRef, useState } from 'react'
import { displayLabel, useT } from '../i18n'
import { useStore } from '../store'
import { clickGeomAction, dispatchGeomAction, geomActionWidget, geomBrowserLayout, geomChoice, geomCommandsAvailable } from './geomBrowserActions'
import { MENU, labelText } from './fltk'
import { sendMirror, useMirror } from './store'
import type { MenuItem, MWidget } from './types'

const drawModes = ['wire', 'hidden', 'shade', 'texture', 'none'] as const
const setActions = ['setOnly', 'setShow', 'setHide', 'setSelect'] as const

function Choice({ widget, label }: { widget?: MWidget; label: string }) {
  return <label className="geom-footer-choice">{label}
    <select value={String(widget?.v ?? '')} disabled={!widget?.act} onChange={e => {
      if (widget && geomCommandsAvailable()) sendMirror({ op: 'pick', id: widget.id, i: Number(e.target.value) })
    }}>
      {(widget?.items as MenuItem[] | undefined)?.filter(i => !i.d && !(i.flags & MENU.INVISIBLE)).map(i =>
        <option key={i.i} value={i.i} disabled={!!(i.flags & MENU.INACTIVE) || labelText(i.label) === 'Multiple'}>{displayLabel(i.label)}</option>)}
    </select>
  </label>
}

export function GeomBrowserFooter({ win }: { win: number }) {
  const t = useT()
  const count = useStore(s => s.tree?.active.length ?? 0)
  useMirror(s => s.widgets)
  const layout = geomBrowserLayout(win)
  const [open, setOpen] = useState<'display' | 'sets' | null>(null)
  const frame = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement | null>(null)
  useEffect(() => {
    if (!open) return
    const outside = (e: PointerEvent) => { if (!frame.current?.contains(e.target as Node)) setOpen(null) }
    window.addEventListener('pointerdown', outside)
    return () => window.removeEventListener('pointerdown', outside)
  }, [open])
  if (!layout) return null
  const surface = geomChoice('Surface', layout)
  const set = geomChoice('Sets', layout)
  return <div ref={frame} className="geom-browser-footer" data-geom-menu onKeyDown={e => {
    if (e.key === 'Escape' && open) {
      e.preventDefault()
      e.stopPropagation()
      setOpen(null)
      trigger.current?.focus()
    }
  }}>
    <span className="geom-footer-count" title={t('geomBrowser.selected', { count })}>{t('geomBrowser.selected', { count })}</span>
    {(['display', 'sets'] as const).map(panel => <button key={panel} type="button" className="ghost geom-footer-trigger" aria-expanded={open === panel}
      onClick={e => { trigger.current = e.currentTarget; setOpen(open === panel ? null : panel) }}>
      {t(`geomBrowser.${panel}`)}<span aria-hidden="true">▾</span>
    </button>)}
    {open === 'display' && <div className="geom-footer-popup" role="group" aria-label={t('geomBrowser.display')}>
      <fieldset disabled={!count}>
        <legend>{t('geomBrowser.selected', { count })}</legend>
        <Choice widget={surface} label={t('geomBrowser.surface')} />
        <div className="geom-footer-choice">
          {t('geomBrowser.drawMode')}
          <select aria-label={t('geomBrowser.drawMode')} value="" onChange={e => {
            const mode = drawModes.find(key => key === e.target.value)
            if (mode) dispatchGeomAction(mode)
          }}>
            <option value="" disabled>{t('geomBrowser.chooseDrawMode')}</option>
            {drawModes.map(mode => <option key={mode} value={mode} disabled={!geomActionWidget(mode, layout)?.act}>{t(`geomBrowser.${mode}`)}</option>)}
          </select>
        </div>
        {(['sub', 'feature'] as const).map(action => {
          const w = geomActionWidget(action, layout)
          return <label className="geom-footer-check" key={action}><input type="checkbox" checked={w?.v === 1} disabled={!w?.act}
            onChange={() => dispatchGeomAction(action)} />{t(`geomBrowser.${action}`)}</label>
        })}
      </fieldset>
    </div>}
    {open === 'sets' && <div className="geom-footer-popup" role="group" aria-label={t('geomBrowser.sets')}>
      <Choice widget={set} label={t('geomBrowser.setTarget')} />
      {setActions.map(action => <button key={action} type="button" className="ghost" disabled={!set?.act || !geomActionWidget(action, layout)?.act}
        onClick={() => {
          if (!geomCommandsAvailable()) return
          clickGeomAction(action)
          setOpen(null)
          trigger.current?.focus()
        }}>{t(`geomBrowser.${action}`)}</button>)}
    </div>}
  </div>
}
