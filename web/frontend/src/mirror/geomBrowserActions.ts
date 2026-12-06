import { api } from '../api/client'
import type { ModelTree } from '../api/types'
import { t } from '../i18n'
import { useStore } from '../store'
import { useViewer } from '../viewer/store'
import { startTransform, useTransform } from '../viewport/transform'
import { askDelete } from './DeleteConfirm'
import { labelText } from './fltk'
import { childKey, sendMirror, useMirror } from './store'
import type { MWidget, TreeItem } from './types'

export function geomBrowserLayout(win?: number) {
  const { windows, widgets, children } = useMirror.getState()
  const browser = win === undefined ? Object.values(windows).find(w => w.role === 'browser' && !w.closing) : windows[win]
  if (!browser || browser.role !== 'browser' || browser.closing) return undefined
  const members = (p: number) => (children[childKey(browser.id, p)] ?? []).map(id => widgets[id])
  const tree = Object.values(widgets).find(w => w.win === browser.id && w.k === 'tree' && w.vis)
  const middle = tree && widgets[tree.p]
  const columns = middle && members(middle.p)
  const left = columns?.find(c => members(c.id).some(w => w.label === '@2<<'))
  const right = columns?.find(c => members(c.id).some(w => w.k === 'box' && labelText(w.label) === 'Clipboard'))
  if (!tree || !middle || !left || !right) return undefined
  const sections = new Map<string, MWidget[]>()
  let section = ''
  for (const w of members(right.id)) {
    if (w.k === 'box' && w.label) section = labelText(w.label)
    else {
      if (!sections.has(section)) sections.set(section, [])
      sections.get(section)!.push(w)
    }
  }
  return { tree, left, right, middle, sections, order: members(left.id) }
}

const actions = {
  copy: ['Clipboard', 'Copy'], cut: ['Clipboard', 'Cut'], paste: ['Clipboard', 'Paste'],
  delete: ['', 'Delete'], clone: ['', 'Clone'],
  all: ['Selection', 'Sel All'], show: ['Selection', 'Show'], hide: ['Selection', 'NoShow'], only: ['Selection', 'Show Only'],
  wire: ['Surface', 'Wire'], hidden: ['Surface', 'Hidden'], shade: ['Surface', 'Shade'], texture: ['Surface', 'Texture'], none: ['Surface', 'None'],
  sub: ['Lines', 'Sub'], feature: ['Lines', 'Feature'],
  setShow: ['Sets', 'Show'], setHide: ['Sets', 'NoShow'], setOnly: ['Sets', 'Show Only'], setSelect: ['Sets', 'Select'],
  up: ['order', '@2<'], down: ['order', '@2>'], top: ['order', '@2<<'], bottom: ['order', '@2>>'],
  promote: ['order', '@<'], demote: ['order', '@>'],
} as const
export type NativeGeomAction = keyof typeof actions
export type GeomAction = NativeGeomAction | 'duplicate' | 'rename' | 'pasteRoot' | 'showAll'

export function geomChoice(section: 'Surface' | 'Sets', layout = geomBrowserLayout()) {
  return layout?.sections.get(section)?.find(w => w.k === 'choice' && w.vis)
}

export function geomActionWidget(action: NativeGeomAction, layout = geomBrowserLayout()) {
  const [section, name] = actions[action]
  const widgets = section === 'order' ? layout?.order : layout?.sections.get(section)
  return widgets?.find(w => ['button', 'light'].includes(w.k) && w.vis && (section === 'order' ? w.label : labelText(w.label)) === name)
}

export function clickGeomAction(action: NativeGeomAction) {
  const w = geomActionWidget(action)
  if (w?.act) sendMirror({ op: 'click', id: w.id })
}

export function geomCommandsAvailable() {
  return !useTransform.getState().mode && !useViewer.getState().open && !useMirror.getState().dialogs.length &&
    !Object.values(useMirror.getState().windows).some(w => w.modal && !w.closing) &&
    !document.querySelector('.modal-backdrop, .studio-modal-backdrop, .ws-modal-backdrop, .python-confirm-shade')
}

export function isTextOrUtility(target: EventTarget | null) {
  if (!(target instanceof Element)) return false
  if (target.closest('input, textarea, select, [contenteditable]:not([contenteditable="false"]), .python-console, .studio-console, .studio-modal-backdrop, .ws-panel, .ws-menu')) return true
  // The right wing's chrome is text UI, while its embedded native FLTK mirror keeps usual keys.
  return !!target.closest('.right-tool-dock, .studio-right') && !target.closest('.right-geometry-native, .studio-fltk-host')
}

export function sameSelection(a: readonly string[], b: readonly string[]) {
  return a.length === b.length && a.every(id => b.includes(id))
}

export function nativeTreeItemClick(tree: MWidget, item: TreeItem, region: 'label' | 'branch', clicks = 0) {
  const rect = item.collapsexy
  if (region === 'branch' && (!rect || !item.kids || rect[2] <= 0 || rect[3] <= 0)) return
  const x = region === 'branch' && rect ? rect[0] + Math.floor(rect[2] / 2) : item.lx + 2
  const y = region === 'branch' && rect ? rect[1] + Math.floor(rect[3] / 2) : item.y + Math.floor(item.h / 2)
  if (x < tree.x || x >= tree.x + tree.w || y < tree.y || y >= tree.y + tree.h) return
  for (const kind of ['push', 'release']) sendMirror({ op: 'mouse', win: tree.win, kind, x, y, b: 1, mods: 0, clicks })
}

export interface GeomTarget {
  ids: string[]
  vehicleId: string
  epoch?: string
}

export function geomTarget(model: ModelTree, ids = model.active): GeomTarget {
  return { ids: [...ids], vehicleId: model.vehicleId, epoch: model.modelEpoch }
}

export function targetMatches(model: ModelTree, target: GeomTarget) {
  return model.vehicleId === target.vehicleId && model.modelEpochValid !== false && model.modelEpoch === target.epoch && sameSelection(model.active, target.ids)
}

async function showAllGeoms() {
  const model = await api.model()
  const active = new Set(model.active)
  for (const geom of model.geoms) if (!geom.shown && !active.has(geom.id)) await api.pick(geom.id, true)
  clickGeomAction('show')
}

async function runGeomAction(action: GeomAction, target?: GeomTarget) {
  if (!geomCommandsAvailable()) return
  if (action === 'all') return clickGeomAction('all')
  if (action === 'showAll') return showAllGeoms()
  const model = await api.model()
  if (!geomCommandsAvailable()) return
  if (target && !targetMatches(model, target)) throw Error(t('geomBrowser.targetChanged'))
  if (action === 'pasteRoot') {
    if (model.active.length) await api.pick('')
    const current = await api.model()
    if (geomCommandsAvailable() && targetMatches(current, geomTarget(model, []))) clickGeomAction('paste')
    return
  }
  const ids = model.active
  if (action === 'paste' && !ids.length && !target) return clickGeomAction('paste')
  if (!ids.length || (action === 'paste' && ids.length !== 1)) return
  if (action === 'delete') {
    const confirmed = geomTarget(model)
    askDelete(() => {
      void useStore.getState().run(async () => {
        const current = await api.model()
        if (!targetMatches(current, confirmed)) throw Error(t('geomBrowser.targetChanged'))
        if (geomCommandsAvailable()) clickGeomAction('delete')
      })
    }, ids.map(id => model.geoms.find(g => g.id === id)?.name ?? id))
    return
  }
  if (action === 'duplicate') {
    const copies = await api.duplicateGeoms(ids)
    if (copies.ids.length) await startTransform('move', copies.ids)
    return
  }
  if (action === 'rename') {
    if (ids.length !== 1) return
    const tree = geomBrowserLayout()?.tree
    const row = (tree?.items as TreeItem[] | undefined)?.find(it => it.ref === ids[0] && it.act)
    if (tree && row) nativeTreeItemClick(tree, row, 'label', 1)
    return
  }
  if (actions[action][0] === 'order' && ids.length !== 1) return
  clickGeomAction(action)
}

export function dispatchGeomAction(action: GeomAction, target?: GeomTarget) {
  void useStore.getState().run(() => runGeomAction(action, target))
}
