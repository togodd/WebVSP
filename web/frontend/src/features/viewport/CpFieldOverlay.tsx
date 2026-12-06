import { useEffect, useMemo } from 'react'
import * as THREE from 'three'
import { Button } from '../../design-system/primitives'
import { useLocale } from '../../i18n'
import { polarRow } from '../../viewer/adb'
import { useViewer } from '../../viewer/store'

function turboColor(t: number): [number, number, number] {
  const x = Math.max(0, Math.min(1, t))
  if (x < 0.25) {
    const u = x / 0.25
    return [0.15 + 0.07 * u, 0.39 + 0.35 * u, 0.92 + 0.05 * u]
  }
  if (x < 0.5) {
    const u = (x - 0.25) / 0.25
    return [0.22 - 0.09 * u, 0.74 + 0.03 * u, 0.97 - 0.6 * u]
  }
  if (x < 0.75) {
    const u = (x - 0.5) / 0.25
    return [0.13 + 0.85 * u, 0.77 + 0.03 * u, 0.37 - 0.29 * u]
  }
  const u = (x - 0.75) / 0.25
  return [0.98 - 0.04 * u, 0.8 - 0.53 * u, 0.08 + 0.19 * u]
}

/** 3D Cp surface mesh mounted inside the unified Three.js scene when a VSPAERO .adb is active. */
export function CpFieldMesh() {
  const open = useViewer((s) => s.open)
  const adb = useViewer((s) => s.adb)
  const caseIndex = useViewer((s) => s.caseIndex)

  const geometry = useMemo(() => {
    if (!open || !adb) return null
    try {
      const c = adb.getCase(caseIndex)
      const nTris = Math.floor(c.tris.length / 3)
      if (!nTris) return null
      const pos = new Float32Array(nTris * 9)
      const col = new Float32Array(nTris * 9)
      const span = Math.max(1e-6, c.cpMax - c.cpMin)
      for (let t = 0; t < nTris; t++) {
        const cpVal = c.cp[t] ?? 0
        const [r, g, b] = turboColor((cpVal - c.cpMin) / span)
        for (let k = 0; k < 3; k++) {
          const vi = c.tris[t * 3 + k] * 3
          const dst = t * 9 + k * 3
          pos[dst] = c.nodes[vi] ?? 0
          pos[dst + 1] = c.nodes[vi + 1] ?? 0
          pos[dst + 2] = c.nodes[vi + 2] ?? 0
          col[dst] = r
          col[dst + 1] = g
          col[dst + 2] = b
        }
      }
      const geo = new THREE.BufferGeometry()
      geo.setAttribute('position', new THREE.BufferAttribute(pos, 3))
      geo.setAttribute('color', new THREE.BufferAttribute(col, 3))
      geo.computeVertexNormals()
      return geo
    } catch {
      return null
    }
  }, [open, adb, caseIndex])

  useEffect(() => () => geometry?.dispose(), [geometry])

  if (!geometry) return null
  return (
    <mesh geometry={geometry} renderOrder={3}>
      <meshStandardMaterial
        vertexColors
        side={THREE.DoubleSide}
        roughness={0.62}
        metalness={0.04}
        polygonOffset
        polygonOffsetFactor={-1}
      />
    </mesh>
  )
}

/** Non-blocking corner HUD for VSPAERO .adb case selection and pressure scale. */
export function CpFieldHud() {
  const zh = useLocale((s) => s.locale === 'zh')
  const open = useViewer((s) => s.open)
  const name = useViewer((s) => s.name)
  const adb = useViewer((s) => s.adb)
  const error = useViewer((s) => s.error)
  const cases = useViewer((s) => s.cases)
  const polar = useViewer((s) => s.polar)
  const caseIndex = useViewer((s) => s.caseIndex)
  const setCaseIndex = useViewer((s) => s.setCaseIndex)
  const close = useViewer((s) => s.close)

  const info = useMemo(() => {
    if (!open || !adb) return null
    try {
      const c = adb.getCase(caseIndex)
      const row = polar ? polarRow(polar, c.mach, c.alpha, c.beta) : undefined
      return { cpMin: c.cpMin, cpMax: c.cpMax, alpha: c.alpha, mach: c.mach, row }
    } catch {
      return null
    }
  }, [open, adb, polar, caseIndex])

  if (!open) return null

  if (!adb || !info) {
    return (
      <div className="vp-cp-hud" data-testid="cp-field-hud" role="alert">
        <div className="vp-cp-head">
          <span className="vp-cp-title" title={name}>
            {zh ? '气动结果加载失败' : 'Aero field error'}{name ? ` · ${name}` : ''}
          </span>
          <Button variant="ghost" size="xs" iconOnly onClick={close} title={zh ? '关闭并恢复视口控制' : 'Close overlay'}>
            ✕
          </Button>
        </div>
        <div style={{ color: 'var(--danger)', lineHeight: 1.45 }}>
          {error || (zh ? '无法解析该 .adb 文件。' : 'Could not parse .adb solution file.')}
        </div>
      </div>
    )
  }

  const fmt = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v.toFixed(3) : '—')

  return (
    <div className="vp-cp-hud" data-testid="cp-field-hud">
      <div className="vp-cp-head">
        <span className="vp-cp-title" title={name}>
          {zh ? '气动压力场 (ΔCp)' : 'Aero Field (ΔCp)'} · {name}
        </span>
        <Button variant="ghost" size="xs" iconOnly onClick={close} title={zh ? '关闭压力场' : 'Close field'}>
          ✕
        </Button>
      </div>

      {cases.length > 0 && (
        <select
          className="vp-cp-select"
          value={caseIndex}
          onChange={(e) => setCaseIndex(Number(e.target.value))}
          aria-label={zh ? '选择气动工况' : 'Select aero case'}
        >
          {cases.map((c, idx) => (
            <option key={idx} value={idx}>
              #{idx + 1} · M={c.mach.toFixed(2)} · α={c.alpha.toFixed(1)}° · β={c.beta.toFixed(1)}°
            </option>
          ))}
        </select>
      )}

      <div>
        <div className="vp-cp-bar" />
        <div className="vp-cp-scale">
          <span>{info.cpMin.toFixed(2)}</span>
          <span>ΔCp</span>
          <span>{info.cpMax.toFixed(2)}</span>
        </div>
      </div>

      {info.row && (
        <div className="vp-cp-metrics">
          <div className="vp-cp-metric">
            <span>CL</span>
            <span>{fmt(info.row.CL ?? info.row.CLtot ?? info.row.CLwtot)}</span>
          </div>
          <div className="vp-cp-metric">
            <span>CDtot</span>
            <span>{fmt(info.row.CDtot ?? info.row.CD ?? info.row.CDwtot)}</span>
          </div>
          <div className="vp-cp-metric">
            <span>L/D</span>
            <span>{fmt(info.row['L/D'] ?? info.row.LoDw)}</span>
          </div>
        </div>
      )}
    </div>
  )
}
