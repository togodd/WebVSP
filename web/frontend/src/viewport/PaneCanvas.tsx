import { useMemo, type ReactNode } from 'react'
import * as THREE from 'three'
import { api } from '../api/client'
import { NO_GEOMS,useStore,type ViewName } from '../store'
import { Navigation } from './camera'
import { CandidateView } from './CandidateView'
import { useCandidateView } from '../agent/candidateView'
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
  bgHex = '#0b0e13',
  lightBg = false,
  extraContent,
  onRotate,
  onAxisView,
}: {
  ortho: boolean
  /** The pane the keys and G / R act in */
  active: boolean
  request: { name: ViewName; n: number }
  gridPlace: GridPlace
  bgHex?: string
  lightBg?: boolean
  extraContent?: ReactNode
  onRotate: () => void
  onAxisView: (view: ViewName) => void
}) {
  const geoms = useStore((s) => s.tree?.geoms ?? NO_GEOMS)
  const shown = geoms.filter((g) => g.shown)
  const setBounds = useStore((s) => s.setBounds)
  const showGrid = useStore((s) => s.grid)
  const candidateOnly = useCandidateView(s => s.mode === 'candidate' && s.meshes.length > 0)
  const paneView = useMemo<PaneView>(() => ({ wireFade: 1 }), [])
  return (
    <PaneViewContext.Provider value={paneView}>
      <color attach="background" args={[bgHex]} />
      <hemisphereLight args={['#ffffff', lightBg ? '#7a8492' : '#3a3a3a', lightBg ? 1.05 : 0.9]} />
      <directionalLight position={[12, -10, 14]} intensity={lightBg ? 0.55 : 0.45} />
      <Navigation
        openVspMouse
        ortho={ortho}
        request={request}
        onRotate={onRotate}
        onAxisView={onAxisView}
        getBounds={async () => {
          const preview = useCandidateView.getState()
          if (preview.focusBounds) return preview.focusBounds
          if (preview.mode === 'candidate' && preview.bounds) return preview.bounds
          const live = await api.bbox()
          if (preview.mode !== 'overlay' || !preview.bounds) return live
          if (!live) return preview.bounds
          return {
            min: live.min.map((v,i) => Math.min(v,preview.bounds!.min[i])) as [number,number,number],
            max: live.max.map((v,i) => Math.max(v,preview.bounds!.max[i])) as [number,number,number],
          }
        }}
        onBounds={setBounds}
        // Fade dense wireframe as the model gets small on screen.
        onFrame={(radii) => (paneView.wireFade = THREE.MathUtils.clamp((14 - radii) / 8, 0, 1))}
      />
      {showGrid && <GroundGrid center={gridPlace.center} size={gridPlace.size} />}
      {!candidateOnly && shown.map((g) => (
        <GeomMesh key={g.id} id={g.id} />
      ))}
      {!candidateOnly && <Overlay />}
      <CandidateView />
      {extraContent}
      {!candidateOnly && <><MoveGizmo />
        <TransformDriver active={active} />
        <TransformAxisLine /></>}
    </PaneViewContext.Provider>
  )
}
