import { useContext } from 'react'
import { displayLabel } from '../../i18n'
import { sendMirror,useMirror } from '../store'
import type { MWidget } from '../types'
import { WindowContext } from '../windowContext'
import { RecursiveChildren } from './childRenderer'
import { BoxFill, InnerLabel, OutsideLabel } from './shared'
import { fontStyle, insideLabel, useChildren } from './widgetUtils'

export function GroupBody({ w }: { w: MWidget }) {
  const parentIsTabs = useMirror((s) => s.widgets[w.p]?.k === 'tabs')
  return (
    <>
      <BoxFill w={w} />
      {!parentIsTabs && w.label && !insideLabel(w) && <OutsideLabel w={w} />}
      <RecursiveChildren win={w.win} parent={w.id} px={w.x} py={w.y} />
    </>
  )
}

export function ScrollBody({ w }: { w: MWidget }) {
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
      <RecursiveChildren win={w.win} parent={w.id} px={w.x} py={w.y} />
    </div>
  )
}

export function BoxBody({ w }: { w: MWidget }) {
  return (
    <>
      <BoxFill w={w} />
      {w.label && (insideLabel(w) ? <InnerLabel w={w} /> : <OutsideLabel w={w} />)}
    </>
  )
}

export function TabsBody({ w }: { w: MWidget }) {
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
      <RecursiveChildren win={w.win} parent={w.id} px={w.x} py={w.y} />
    </>
  )
}
