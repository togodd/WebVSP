import { useContext,type CSSProperties } from 'react'
import { useLocale } from '../i18n'
import { GlBody,ImageBody } from './Custom'
import { useMirror } from './store'
import type { MWidget } from './types'
import { BoxBody,GroupBody,ScrollBody,TabsBody } from './widgets/Containers'
import { CounterBody,DialBody,InputBody,ProgressBody,RollerBody,SliderBody,TextBody } from './widgets/Inputs'
import { BrowserBody,TreeBody } from './widgets/ListsAndTables'
import { ButtonBody,CheckBody,ChoiceBody,InputChoiceBody,LightBody,MenuButtonBody } from './widgets/Selectors'
import { ChildRenderer, type ChildProps } from './widgets/childRendererContext'
import { tipOf, useChildren } from './widgets/widgetUtils'
import { WindowContext } from './windowContext'

export function WidgetChildren({ win, parent, px, py }: { win: number; parent: number; px: number; py: number }) {
  const ids = useChildren(win, parent)
  return (
    <>
      {ids.map((id) => (
        <WidgetView key={id} id={id} px={px} py={py} />
      ))}
    </>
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

export function Body({ w }: { w: MWidget }) {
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
    case 'roller':
      return <RollerBody w={w} />
    case 'dial':
      return <DialBody w={w} />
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

function renderWidgetChildren(props: ChildProps) {
  return <WidgetChildren {...props} />
}

export function Children(props: ChildProps) {
  return <ChildRenderer.Provider value={renderWidgetChildren}><WidgetChildren {...props} /></ChildRenderer.Provider>
}
