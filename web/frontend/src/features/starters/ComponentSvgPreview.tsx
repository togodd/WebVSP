import type { AirfoilPreset, ComponentDomain } from './componentCatalog.generated'

interface PreviewProps {
  airfoil?: AirfoilPreset
  svgKind?: string
  domain?: ComponentDomain
  className?: string
  label?: string
}

function airfoilPath(points: Array<[number, number]>): { path: string; viewBox: string; width: number; chordY: number } {
  const xs = points.map(([x]) => x)
  const ys = points.map(([, y]) => y)
  const minX = Math.min(...xs)
  const maxX = Math.max(...xs)
  const minY = Math.min(...ys)
  const maxY = Math.max(...ys)
  const width = Math.max(maxX - minX, 1e-6)
  const height = Math.max(maxY - minY, 1e-6)
  const padX = width * 0.08
  const padY = height * 0.22
  const path = points
    .map(([x, y], index) => `${index === 0 ? 'M' : 'L'}${(x - minX).toFixed(5)} ${(maxY - y).toFixed(5)}`)
    .join(' ') + ' Z'
  return {
    path,
    width,
    chordY: maxY,
    viewBox: `${-padX} ${-padY} ${width + padX * 2} ${height + padY * 2}`,
  }
}

function AirfoilDrawing({ airfoil }: { airfoil: AirfoilPreset }) {
  const points = airfoil.preview_xy?.filter(
    (point): point is [number, number] => Array.isArray(point) && point.length >= 2 && point.every(Number.isFinite),
  ) ?? []
  if (points.length < 3) return <EngineeringDrawing svgKind="airfoil" />
  const { path, viewBox, width, chordY } = airfoilPath(points)
  return (
    <svg className="component-preview-svg" viewBox={viewBox} role="img" aria-label={airfoil.name}>
      <path className="component-preview-chord" d={`M0 ${chordY.toFixed(5)} H${width.toFixed(5)}`} vectorEffect="non-scaling-stroke" />
      <path className="component-preview-fill" d={path} vectorEffect="non-scaling-stroke" />
      <circle className="component-preview-node" cx="0" cy={chordY.toFixed(5)} r="0.012" vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

function WingDrawing({ tail = false }: { tail?: boolean }) {
  return (
    <svg className="component-preview-svg" viewBox="0 0 240 120" aria-hidden="true">
      <path className="component-preview-guide" d="M20 60 H220" vectorEffect="non-scaling-stroke" />
      <path
        className="component-preview-fill"
        d={tail ? 'M112 18 L128 18 L168 94 L142 102 Z M112 18 L92 30 L70 96 L98 94 Z' : 'M112 14 L128 14 L218 94 L198 102 Z M112 14 L96 24 L22 102 L42 94 Z'}
        vectorEffect="non-scaling-stroke"
      />
      <path className="component-preview-detail" d={tail ? 'M120 22 V96 M76 84 H164' : 'M120 22 V98 M44 82 H196'} vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

function BodyDrawing() {
  return (
    <svg className="component-preview-svg" viewBox="0 0 240 120" aria-hidden="true">
      <path className="component-preview-guide" d="M16 60 H224" vectorEffect="non-scaling-stroke" />
      <path className="component-preview-fill" d="M18 60 C42 38 70 38 112 44 C156 50 194 54 222 60 C194 66 156 70 112 76 C70 82 42 82 18 60 Z" vectorEffect="non-scaling-stroke" />
      <path className="component-preview-detail" d="M52 50 V70 M88 46 V74 M136 50 V70 M180 54 V66" vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

function PropulsionDrawing() {
  return (
    <svg className="component-preview-svg" viewBox="0 0 240 120" aria-hidden="true">
      <path className="component-preview-guide" d="M20 60 H220" vectorEffect="non-scaling-stroke" />
      <path className="component-preview-fill" d="M58 42 C82 28 142 28 170 44 L188 60 L170 76 C142 92 82 92 58 78 Z" vectorEffect="non-scaling-stroke" />
      <circle className="component-preview-detail" cx="176" cy="60" r="18" vectorEffect="non-scaling-stroke" />
      <path className="component-preview-detail" d="M176 22 C166 38 166 44 176 42 C186 44 186 38 176 22 Z M176 98 C166 82 166 76 176 78 C186 76 186 82 176 98 Z" vectorEffect="non-scaling-stroke" />
      <path className="component-preview-detail" d="M72 50 H150 M72 70 H150" vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

function AircraftDrawing() {
  return (
    <svg className="component-preview-svg" viewBox="0 0 240 120" aria-hidden="true">
      <path className="component-preview-guide" d="M16 60 H224" vectorEffect="non-scaling-stroke" />
      <path className="component-preview-fill" d="M118 24 L126 24 L134 88 L126 96 L118 88 Z M118 52 L52 70 L48 78 L118 72 Z M126 52 L192 70 L196 78 L126 72 Z M118 82 L94 96 L92 102 L120 96 Z M126 82 L150 96 L152 102 L124 96 Z" vectorEffect="non-scaling-stroke" />
      <path className="component-preview-detail" d="M122 30 V90 M60 74 H184" vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

function GearDrawing() {
  return (
    <svg className="component-preview-svg" viewBox="0 0 240 120" aria-hidden="true">
      <path className="component-preview-guide" d="M28 26 H212" vectorEffect="non-scaling-stroke" />
      <path className="component-preview-fill" d="M92 26 L108 26 L126 78 L112 84 Z M150 30 H198 L188 78 H160 Z" vectorEffect="non-scaling-stroke" />
      <circle className="component-preview-fill" cx="112" cy="91" r="17" vectorEffect="non-scaling-stroke" />
      <circle className="component-preview-fill" cx="184" cy="91" r="17" vectorEffect="non-scaling-stroke" />
      <circle className="component-preview-detail" cx="112" cy="91" r="6" vectorEffect="non-scaling-stroke" />
      <circle className="component-preview-detail" cx="184" cy="91" r="6" vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

function PackagingDrawing({ cabin = false }: { cabin?: boolean }) {
  return (
    <svg className="component-preview-svg" viewBox="0 0 240 120" aria-hidden="true">
      <path className="component-preview-guide" d="M24 92 H216" vectorEffect="non-scaling-stroke" />
      {cabin ? (
        <>
          <path className="component-preview-fill" d="M34 34 C34 22 206 22 206 34 V82 C206 94 34 94 34 82 Z" vectorEffect="non-scaling-stroke" />
          {[64, 96, 128, 160].map((x) => (
            <g key={x}>
              <path className="component-preview-detail" d={`M${x - 8} 78 V56 H${x + 8} V78 M${x - 8} 56 L${x - 4} 48 H${x + 4} L${x + 8} 56`} vectorEffect="non-scaling-stroke" />
            </g>
          ))}
        </>
      ) : (
        <>
          <path className="component-preview-fill" d="M58 38 L150 24 L202 46 L110 62 Z M58 38 V84 L110 102 V62 Z M110 62 L202 46 V90 L110 102 Z" vectorEffect="non-scaling-stroke" />
          <path className="component-preview-detail" d="M84 32 L136 56 M84 47 V93 M136 56 V98" vectorEffect="non-scaling-stroke" />
        </>
      )}
    </svg>
  )
}

function EngineeringDrawing({ svgKind, domain }: { svgKind?: string; domain?: ComponentDomain }) {
  const kind = (svgKind ?? domain ?? '').toLowerCase()
  if (kind.includes('aircraft') || kind.includes('reference')) return <AircraftDrawing />
  if (kind.includes('wing') || kind === 'lifting') return <WingDrawing />
  if (kind.includes('tail') || kind.includes('empennage')) return <WingDrawing tail />
  if (kind.includes('fuselage') || kind.includes('body') || kind.includes('loft')) return <BodyDrawing />
  if (kind.includes('prop') || kind.includes('nacelle') || kind.includes('duct') || kind.includes('rotor')) return <PropulsionDrawing />
  if (kind.includes('gear') || kind.includes('landing')) return <GearDrawing />
  if (kind.includes('cabin') || kind.includes('seat') || kind.includes('crew')) return <PackagingDrawing cabin />
  if (kind.includes('payload') || kind.includes('bay') || kind.includes('packaging') || kind.includes('box')) return <PackagingDrawing />
  return (
    <svg className="component-preview-svg" viewBox="0 0 240 120" aria-hidden="true">
      <path className="component-preview-guide" d="M24 60 H216 M120 20 V100" vectorEffect="non-scaling-stroke" />
      <path className="component-preview-fill" d="M52 76 L92 40 L152 40 L192 76 L152 92 L92 92 Z" vectorEffect="non-scaling-stroke" />
      <path className="component-preview-detail" d="M92 40 L120 76 L152 40 M52 76 L120 76 L192 76" vectorEffect="non-scaling-stroke" />
    </svg>
  )
}

export function ComponentSvgPreview({ airfoil, svgKind, domain, className = '', label }: PreviewProps) {
  return (
    <div className={`component-lib-preview component-preview ${className}`.trim()}>
      {airfoil ? <AirfoilDrawing airfoil={airfoil} /> : <EngineeringDrawing svgKind={svgKind} domain={domain} />}
      {label && <span className="component-preview-label">{label}</span>}
    </div>
  )
}
