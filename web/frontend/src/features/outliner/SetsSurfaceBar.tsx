/**
 * Collapsible single-line Sets / Surface / Lines footer for the Left Outliner.
 * Reactively subscribes to the headless native FLTK GeomBrowser widgets so all
 * Surface modes, Line toggles, and Set operations execute authentic OpenVSP commands.
 */
import { useMemo, useState } from 'react'
import { displayLabel, useT, type I18nKey } from '../../i18n'
import { labelText } from '../../lib/fltkLabel'
import { childKey, sendMirror, useMirror } from '../../mirror/store'
import type { MWidget, MenuItem } from '../../mirror/types'

const SURFACE_BTNS: ReadonlyArray<{ raw: string; labelKey: I18nKey }> = [
  { raw: 'Wire', labelKey: 'outliner.surfaceWire' },
  { raw: 'Hidden', labelKey: 'outliner.surfaceHidden' },
  { raw: 'Shade', labelKey: 'outliner.surfaceShade' },
  { raw: 'Texture', labelKey: 'outliner.surfaceTex' },
  { raw: 'None', labelKey: 'outliner.surfaceNone' },
]

const LINE_BTNS: ReadonlyArray<{ raw: string; labelKey: I18nKey }> = [
  { raw: 'Sub', labelKey: 'outliner.lineSub' },
  { raw: 'Feature', labelKey: 'outliner.lineFeature' },
]

const SET_BTNS: ReadonlyArray<{ raw: string; labelKey: I18nKey }> = [
  { raw: 'Show', labelKey: 'outliner.setShow' },
  { raw: 'NoShow', labelKey: 'outliner.setHide' },
  { raw: 'Show Only', labelKey: 'outliner.setOnly' },
  { raw: 'Select', labelKey: 'outliner.setSelect' },
]

export function SetsSurfaceBar() {
  const t = useT()
  const [open, setOpen] = useState(false)

  const windows = useMirror((s) => s.windows)
  const widgets = useMirror((s) => s.widgets)
  const children = useMirror((s) => s.children)

  const sections = useMemo(() => {
    const browser = Object.values(windows).find((w) => w.role === 'browser' && !w.closing)
    if (!browser) return null
    const members = (p: number) =>
      (children[childKey(browser.id, p)] ?? [])
        .map((id) => widgets[id])
        .filter((w): w is MWidget => Boolean(w))

    const tree = Object.values(widgets).find((w) => w.win === browser.id && w.k === 'tree' && w.vis)
    const middle = tree ? widgets[tree.p] : undefined
    const columns = middle ? members(middle.p) : undefined
    const right = columns?.find((c) =>
      members(c.id).some((w) => w.k === 'box' && labelText(w.label) === 'Clipboard'),
    )
    if (!right) return null

    const map = new Map<string, MWidget[]>()
    let sec = ''
    for (const w of members(right.id)) {
      if (w.k === 'box' && w.label) {
        sec = labelText(w.label)
      } else {
        const list = map.get(sec) ?? []
        list.push(w)
        map.set(sec, list)
      }
    }
    return map
  }, [windows, widgets, children])

  if (!sections) return null

  const findBtn = (section: string, rawLabel: string) =>
    sections
      .get(section)
      ?.find((w) => (w.k === 'button' || w.k === 'light') && w.vis && labelText(w.label) === rawLabel)

  const setChoice = sections.get('Sets')?.find((w) => w.k === 'choice' && w.vis)
  const setItems = ((setChoice?.items ?? []) as MenuItem[]).filter(
    (it) => it.d === 0 && !(it.flags & 0x10) && Boolean(it.label),
  )
  const currentSetIdx = typeof setChoice?.v === 'number' ? setChoice.v : 0

  return (
    <div className={`sets-bar${open ? ' is-open' : ''}`} data-testid="outliner-sets-bar">
      <button
        type="button"
        className="sets-bar-toggle"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
      >
        <span>{t('outliner.setsDisplay')}</span>
        <span className="sets-bar-chevron" aria-hidden="true">
          {open ? '▾' : '▸'}
        </span>
      </button>

      {open && (
        <div className="sets-bar-body">
          <div className="sets-bar-group">
            <div className="sets-bar-label">{t('outliner.surface')}</div>
            <div className="sets-btn-row">
              {SURFACE_BTNS.map((b) => {
                const w = findBtn('Surface', b.raw)
                return (
                  <button
                    key={b.raw}
                    type="button"
                    className={`sets-mini-btn${w?.v ? ' is-on' : ''}`}
                    disabled={!w?.act}
                    onClick={() => w && sendMirror({ op: 'click', id: w.id })}
                  >
                    {t(b.labelKey)}
                  </button>
                )
              })}
            </div>
          </div>

          <div className="sets-bar-group">
            <div className="sets-bar-label">{t('outliner.lines')}</div>
            <div className="sets-btn-row">
              {LINE_BTNS.map((b) => {
                const w = findBtn('Lines', b.raw)
                return (
                  <button
                    key={b.raw}
                    type="button"
                    className={`sets-mini-btn${w?.v ? ' is-on' : ''}`}
                    disabled={!w?.act}
                    onClick={() => w && sendMirror({ op: 'click', id: w.id })}
                  >
                    {t(b.labelKey)}
                  </button>
                )
              })}
            </div>
          </div>

          {setChoice && (
            <div className="sets-bar-group">
              <div className="sets-bar-label">{t('outliner.sets')}</div>
              <select
                className="sets-select"
                value={currentSetIdx}
                disabled={!setChoice.act}
                onChange={(e) => {
                  const i = Number(e.target.value)
                  if (Number.isFinite(i)) sendMirror({ op: 'pick', id: setChoice.id, i })
                }}
              >
                {setItems.map((it) => (
                  <option key={it.i} value={it.i} disabled={(it.flags & 1) !== 0}>
                    {displayLabel(it.label)}
                  </option>
                ))}
              </select>
              <div className="sets-btn-row">
                {SET_BTNS.map((b) => {
                  const w = findBtn('Sets', b.raw)
                  return (
                    <button
                      key={b.raw}
                      type="button"
                      className="sets-mini-btn"
                      disabled={!w?.act}
                      onClick={() => w && sendMirror({ op: 'click', id: w.id })}
                    >
                      {t(b.labelKey)}
                    </button>
                  )
                })}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}
