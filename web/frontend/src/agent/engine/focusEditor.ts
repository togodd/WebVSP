/** Native FLTK geometry editor focus bridge (C++/WASM WebMirror::FocusGeomEditor). */
import { focusGeomEditor } from '../../api/wasmEngine'
import { useStore } from '../../store'

export async function openNativeGeomEditor(geomId: string): Promise<void> {
  await focusGeomEditor(geomId)
  const store = useStore.getState()
  if (store.geomsById[geomId]) {
    store.select(geomId)
  }
  window.dispatchEvent(new CustomEvent('webvsp:focus-geom-editor', { detail: { geomId } }))
}
