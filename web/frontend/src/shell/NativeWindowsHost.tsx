import { DeleteConfirm } from '../mirror/DeleteConfirm'
import { DialogHost } from '../mirror/Dialogs'
import type { MWindow } from '../mirror/types'
import { FloatingWindow } from '../mirror/Window'

export function NativeWindowsHost({
  floating,
  mainWin,
}: {
  floating: MWindow[]
  mainWin?: MWindow
}) {
  return (
    <>
      {floating.map((w, i) => (
        <FloatingWindow key={w.id} win={w} index={i} origin={mainWin} />
      ))}
      <DialogHost />
      <DeleteConfirm />
    </>
  )
}
