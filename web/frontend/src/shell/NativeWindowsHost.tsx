import { DeleteConfirm } from '../mirror/DeleteConfirm'
import { DialogHost } from '../mirror/Dialogs'
import type { MWindow } from '../mirror/types'
import { FloatingWindow } from '../mirror/Window'
import { useLayoutStore } from './layoutStore'

export function NativeWindowsHost({
  floating,
  mainWin,
}: {
  floating: MWindow[]
  mainWin?: MWindow
}) {
  const handleDock = (winId: number) => {
    useLayoutStore.getState().setWindowDock(winId, 'docked')
    useLayoutStore.getState().focusParams(winId)
  }

  return (
    <>
      {floating.map((w, i) => (
        <FloatingWindow
          key={w.id}
          win={w}
          index={i}
          origin={mainWin}
          onDock={handleDock}
        />
      ))}
      <DialogHost />
      <DeleteConfirm />
    </>
  )
}
