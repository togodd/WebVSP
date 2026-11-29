import { useMemo } from 'react'
import * as THREE from 'three'
import { api } from '../api/client'
import { NO_GEOMS,useStore,type ViewName } from '../store'
import { Navigation } from './camera'
import { CandidateView } from './CandidateView'
import { GeomMesh } from './GeomMesh'
import { type GridPlace,GroundGrid } from './GroundGrid'
import { MoveGizmo } from './MoveGizmo'
import { Overlay } from './Overlay'
import { type PaneView,PaneViewContext } from './paneContext'
import { TransformAxisLine,TransformDriver } from './transform'

/** One pane's 3D scene: its own camera (view and projection), the shared model. */
export function Scene({
  ortho,
  request,
  gridPlace,
  active,
  onRotate,
  onAxisView,
}: {
  ortho: boolean
  /** The pane the keys and G / R act in */
  active: boolean
  request: { name: ViewName; n: number }
  gridPlace: GridPlace
  onRotate: () => void
  onAxisView: (view: ViewName) => void
}) {
  const geoms = useStore((s) => s.tree?.geoms ?? NO_GEOMS)
  const shown = geoms.filter((g) => g.shown)
  const setBounds = useStore((s) => s.setBounds)
  const showGrid = useStore((s) => s.grid)
  const paneView = useMemo<PaneView>(() => ({ wireFade: 1 }), [])
  return (
    <PaneViewContext.Provider value={paneView}>
      <color attach="background" args={['#161616']} />
      <hemisphereLight args={['#ffffff', '#3a3a3a', 0.9]} />
      <Navigation
        openVspMouse
        ortho={ortho}
        request={request}
        onRotate={onRotate}
        onAxisView={onAxisView}
        getBounds={api.bbox}
        onBounds={setBounds}
        // Fade dense wireframe as the model gets small on screen.
        onFrame={(radii) => (paneView.wireFade = THREE.MathUtils.clamp((14 - radii) / 8, 0, 1))}
      />
      {showGrid && <GroundGrid center={gridPlace.center} size={gridPlace.size} />}
      {shown.map((g) => (
        <GeomMesh key={g.id} id={g.id} />
      ))}
      <Overlay />
      <CandidateView />
      <MoveGizmo />
      <TransformDriver active={active} />
      <TransformAxisLine />
    </PaneViewContext.Provider>
  )
}
