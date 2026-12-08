/**
 * Full 3D VSPAERO `.adb` Aerodynamic Field Overlay & HUD (Phase A M2 · B3):
 * Re-exports `CpFieldMesh` and renders the non-blocking corner post-processing HUD.
 */
import { useEffect, useMemo, useState } from 'react'
import type { LedgerFidelity } from '../../agent/transport/ledgerClient'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { convertFromSi, displayUnit, M2_PER_FT2, M_PER_FT, useUnitStore } from '../../domain/units/unitSystem'
import { t, useLocale } from '../../i18n'
import { polarRow } from '../../viewer/adb'
import { useViewer, type AdbQuantity } from '../../viewer/store'
import { FidelityDisclosure } from '../engineering-deck/FidelityDisclosure'
import { getEffectiveRange, RAMP_CSS } from './cpFieldGeometry'

export { CpFieldMesh } from './CpFieldMesh'

function readCoeff(row: Record<string, number>, keys: string[]): number | undefined {
  for (const k of keys) {
    const v = row[k]
    if (typeof v === 'number' && Number.isFinite(v)) return v
  }
  return undefined
}

const FULL_COEFFS: Array<{ label: string; keys: string[] }> = [
  { label: 'CLtot', keys: ['CLtot', 'CL', 'CLwtot'] },
  { label: 'CDo', keys: ['CDo'] },
  { label: 'CDi', keys: ['CDi'] },
  { label: 'CDtot', keys: ['CDtot', 'CD', 'CDwtot'] },
  { label: 'CStot', keys: ['CStot', 'CS'] },
  { label: 'L/D', keys: ['L/D', 'LoDw'] },
  { label: 'E', keys: ['E'] },
  { label: 'CMx', keys: ['CMxtot', 'CMx'] },
  { label: 'CMy', keys: ['CMytot', 'CMy'] },
  { label: 'CMz', keys: ['CMztot', 'CMz'] },
]

function usefulComment(comment?: string): string {
  if (!comment) return ''
  const s = comment.trim()
  if (!s || /^no comment$/i.test(s) || /^case:\s*\d+$/i.test(s)) return ''
  return s
}

/**
 * Non-blocking corner HUD for VSPAERO `.adb` post-processing.
 * E2E selector invariants preserved:
 *  - Close `✕` button is the FIRST `<button>` inside `[data-testid="cp-field-hud"]`.
 *  - `.vp-cp-select` is exclusively the case `<select>` (option values '0', '1', ...).
 *  - `.vp-cp-metric` strictly renders the 3 headline KPIs (`CL`, `CDtot`, `L/D`).
 */
export function CpFieldHud() {
  const zh = useLocale((s) => s.locale === 'zh')
  const open = useViewer((s) => s.open)
  const name = useViewer((s) => s.name)
  const adb = useViewer((s) => s.adb)
  const error = useViewer((s) => s.error)
  const cases = useViewer((s) => s.cases)
  const polar = useViewer((s) => s.polar)
  const caseIndex = useViewer((s) => s.caseIndex)
  const quantity = useViewer((s) => s.quantity)
  const smooth = useViewer((s) => s.smooth)
  const wireframe = useViewer((s) => s.wireframe)
  const wakes = useViewer((s) => s.wakes)
  const wakeSurfaces = useViewer((s) => s.wakeSurfaces)
  const mirror = useViewer((s) => s.mirror)
  const showCG = useViewer((s) => s.showCG)
  const showAxes = useViewer((s) => s.showAxes)
  const manualRange = useViewer((s) => s.manualRange)
  const setCaseIndex = useViewer((s) => s.setCaseIndex)
  const setQuantity = useViewer((s) => s.setQuantity)
  const setDisplayOption = useViewer((s) => s.setDisplayOption)
  const close = useViewer((s) => s.close)
  const unitSystem = useUnitStore((s) => s.system)
  const baselineLenUnit = useLedgerStore((s) => s.ledger?.baseline?.length_unit ?? null)
  const buildupFidelity = useLedgerStore((s) => s.ledger?.buildup?.fidelity ?? null)

  const info = useMemo(() => {
    if (!open || !adb) return null
    try {
      const safeIdx = adb.caseCount > 0 ? Math.max(0, Math.min(caseIndex, adb.caseCount - 1)) : 0
      const c = adb.getCase(safeIdx)
      const { stats, range } = getEffectiveRange(adb, c, safeIdx, quantity, wakeSurfaces, manualRange)
      const row = polar ? polarRow(polar, c.mach, c.alpha, c.beta) : undefined
      return { c, stats, range, row }
    } catch {
      return null
    }
  }, [open, adb, polar, caseIndex, quantity, wakeSurfaces, manualRange])

  const [minDraft, setMinDraft] = useState<string | null>(null)
  const [maxDraft, setMaxDraft] = useState<string | null>(null)
  useEffect(() => {
    setMinDraft(null)
    setMaxDraft(null)
  }, [manualRange === null, quantity, caseIndex])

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

  const h = adb.header
  const isVlm = h.modelType === 1
  const totalCases = adb.caseCount
  const fmt = (v: unknown) => (typeof v === 'number' && Number.isFinite(v) ? v.toFixed(3) : '—')
  const lenU = displayUnit('m', unitSystem)
  const areaU = displayUnit('m²', unitSystem)
  const fmtRefLen = (v: number) => {
    if (!Number.isFinite(v)) return '—'
    if (!baselineLenUnit) return Number(v.toPrecision(4)).toString()
    const siVal = baselineLenUnit === 'ft' ? v * M_PER_FT : v
    return `${Number(convertFromSi(siVal, 'm', unitSystem).value.toPrecision(4))} ${lenU}`
  }
  const fmtRefArea = (v: number) => {
    if (!Number.isFinite(v)) return '—'
    if (!baselineLenUnit) return Number(v.toPrecision(4)).toString()
    const siVal = baselineLenUnit === 'ft' ? v * M2_PER_FT2 : v
    return `${Number(convertFromSi(siVal, 'm²', unitSystem).value.toPrecision(4))} ${areaU}`
  }
  const adbFidelity: LedgerFidelity = buildupFidelity ?? {
    domain: 'buildup_vspaero',
    title: isVlm ? 'VSPAERO VLM Inviscid Potential Flow' : 'VSPAERO Panel Inviscid Potential Flow',
    level: 'L3_Inviscid_Potential',
    method: isVlm ? 'OpenVSP 3.55.0 VSPAERO Vortex Lattice Method (VLM)' : 'OpenVSP 3.55.0 VSPAERO 3D Panel Method',
    regime: 'Attached subsonic/low-transonic potential flow (M < 0.72 without WaveDrag)',
    assumptions: ['Steady, inviscid, irrotational potential flow over rigid geometry with prescribed wake'],
    limitations: [
      'Inviscid potential flow: does not resolve viscous separation, post-stall lift drop, or transonic shock buffeting',
    ],
    reference: 'OpenVSP 3.55.0 VSPAERO User Documentation',
  }
  const quantityLabel = (q: AdbQuantity): string => {
    if (q === 'cp') return isVlm ? t('viewer.cpVlm') : t('viewer.cp')
    if (q === 'cpSteady') return isVlm ? t('viewer.steadyCpVlm') : t('viewer.steadyCp')
    if (q === 'cpUnsteady') return isVlm ? t('viewer.unsteadyCpVlm') : t('viewer.unsteadyCp')
    if (q === 'gamma') return t('viewer.vorticity')
    return t('viewer.shaded')
  }
  const caseComment = usefulComment(cases[caseIndex]?.comment)
  const autoMode = manualRange === null
  const [rangeMin, rangeMax] = info.range

  return (
    <div className="vp-cp-hud" data-testid="cp-field-hud">
      <div className="vp-cp-head">
        <span className="vp-cp-title" title={name}>
          {quantityLabel(quantity)} · {name}
        </span>
        <Button variant="ghost" size="xs" iconOnly onClick={close} title={zh ? '关闭压力场' : 'Close field'}>
          ✕
        </Button>
      </div>

      {totalCases > 0 && (
        <div className="vp-cp-case-row">
          <button
            type="button"
            className="vp-cp-step-btn"
            data-testid="cp-case-prev"
            disabled={caseIndex <= 0}
            title={t('viewer.prevCase')}
            onClick={() => setCaseIndex(caseIndex - 1)}
          >
            ◀
          </button>
          <select
            className="vp-cp-select"
            value={caseIndex}
            onChange={(e) => setCaseIndex(Number(e.target.value))}
            aria-label={zh ? '选择气动工况' : 'Select aero case'}
          >
            {Array.from({ length: totalCases }, (_, idx) => {
              const ci = cases[idx]
              const label = ci
                ? `#${idx + 1} · M=${ci.mach.toFixed(2)} · α=${ci.alpha.toFixed(1)}° · β=${ci.beta.toFixed(1)}°`
                : `${h.timeAccurate ? 'Step' : 'Case'} #${idx + 1}`
              return (
                <option key={idx} value={idx}>
                  {label}
                </option>
              )
            })}
          </select>
          <button
            type="button"
            className="vp-cp-step-btn"
            data-testid="cp-case-next"
            disabled={caseIndex >= totalCases - 1}
            title={t('viewer.nextCase')}
            onClick={() => setCaseIndex(caseIndex + 1)}
          >
            ▶
          </button>
        </div>
      )}
      {caseComment && <div className="vp-cp-comment">{caseComment}</div>}

      <select
        className="vp-cp-field-select"
        data-testid="cp-quantity-select"
        value={quantity}
        onChange={(e) => setQuantity(e.target.value as AdbQuantity)}
        aria-label={zh ? '物理场切换' : 'Aerodynamic field quantity'}
      >
        <option value="cp">{quantityLabel('cp')}</option>
        <option value="cpSteady">{quantityLabel('cpSteady')}</option>
        <option value="cpUnsteady">{quantityLabel('cpUnsteady')}</option>
        <option value="gamma">{quantityLabel('gamma')}</option>
        <option value="shaded">{quantityLabel('shaded')}</option>
      </select>

      <div className="vp-cp-toggles" data-testid="cp-display-toggles">
        <label><input type="checkbox" checked={smooth} onChange={(e) => setDisplayOption('smooth', e.target.checked)} /><span>{t('viewer.smooth')}</span></label>
        <label><input type="checkbox" checked={wireframe} onChange={(e) => setDisplayOption('wireframe', e.target.checked)} /><span>{t('viewer.mesh')}</span></label>
        <label><input type="checkbox" checked={wakes} onChange={(e) => setDisplayOption('wakes', e.target.checked)} /><span>{t('viewer.wakes')}</span></label>
        <label><input type="checkbox" checked={wakeSurfaces} onChange={(e) => setDisplayOption('wakeSurfaces', e.target.checked)} /><span>{t('viewer.wakeSurfaces')}</span></label>
        <label><input type="checkbox" checked={mirror} onChange={(e) => setDisplayOption('mirror', e.target.checked)} /><span>{t('viewer.reflect')}</span></label>
        <label><input type="checkbox" checked={showCG} onChange={(e) => setDisplayOption('showCG', e.target.checked)} /><span>{t('viewer.cg')}</span></label>
        <label><input type="checkbox" checked={showAxes} onChange={(e) => setDisplayOption('showAxes', e.target.checked)} /><span>{t('viewer.axes')}</span></label>
      </div>

      {quantity !== 'shaded' && (
        <div className="vp-cp-colorbar-wrap">
          <div className="vp-cp-bar" style={{ background: RAMP_CSS }} />
          <div className="vp-cp-scale">
            <span>{rangeMin.toFixed(2)}</span>
            <span>{((rangeMin + rangeMax) * 0.5).toFixed(2)}</span>
            <span>{rangeMax.toFixed(2)}</span>
          </div>
          <div className="vp-cp-range-row">
            <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}>
              <input
                type="checkbox"
                data-testid="cp-range-auto"
                checked={autoMode}
                onChange={(e) =>
                  setDisplayOption('manualRange', e.target.checked ? null : [info.stats.auto[0], info.stats.auto[1]])
                }
              />
              <span>{t('viewer.autoRange')}</span>
            </label>
            <input
              type="text"
              inputMode="decimal"
              aria-label={t('viewer.min')}
              data-testid="cp-range-min"
              className="vp-cp-range-input"
              disabled={autoMode}
              value={minDraft ?? Number(rangeMin.toFixed(3)).toString()}
              onChange={(e) => {
                const raw = e.target.value
                setMinDraft(raw)
                const v = parseFloat(raw)
                if (Number.isFinite(v)) setDisplayOption('manualRange', [v, Math.max(v + 1e-4, rangeMax)])
              }}
              onBlur={() => setMinDraft(null)}
            />
            <input
              type="text"
              inputMode="decimal"
              aria-label={t('viewer.max')}
              data-testid="cp-range-max"
              className="vp-cp-range-input"
              disabled={autoMode}
              value={maxDraft ?? Number(rangeMax.toFixed(3)).toString()}
              onChange={(e) => {
                const raw = e.target.value
                setMaxDraft(raw)
                const v = parseFloat(raw)
                if (Number.isFinite(v)) setDisplayOption('manualRange', [Math.min(rangeMin, v - 1e-4), v])
              }}
              onBlur={() => setMaxDraft(null)}
            />
          </div>
        </div>
      )}

      {info.row && (
        <>
          <div className="vp-cp-metrics">
            <div className="vp-cp-metric"><span>CL</span><span>{fmt(readCoeff(info.row, ['CLtot', 'CL', 'CLwtot']))}</span></div>
            <div className="vp-cp-metric"><span>CDtot</span><span>{fmt(readCoeff(info.row, ['CDtot', 'CD', 'CDwtot']))}</span></div>
            <div className="vp-cp-metric"><span>L/D</span><span>{fmt(readCoeff(info.row, ['L/D', 'LoDw']))}</span></div>
          </div>
          <div className="vp-cp-coeffs" data-testid="cp-coeffs-grid">
            {FULL_COEFFS.map((item) => {
              const val = readCoeff(info.row!, item.keys)
              if (val === undefined) return null
              return (
                <div key={item.label} className="vp-cp-coeff-row" data-testid={`cp-coeff-${item.label}`}>
                  <span>{item.label}</span>
                  <span>{val.toFixed(4)}</span>
                </div>
              )
            })}
          </div>
        </>
      )}

      <div className="vp-cp-ref-grid" data-testid="cp-ref-grid">
        <div><span>Sref</span><span>{fmtRefArea(h.sref)}</span></div>
        <div><span>Bref</span><span>{fmtRefLen(h.bref)}</span></div>
        <div><span>Cref</span><span>{fmtRefLen(h.cref)}</span></div>
        <div>
          <span>{t('viewer.modelRow')}</span>
          <span>
            {isVlm ? t('viewer.vlm') : t('viewer.panel')}
            {h.symmetry ? t('viewer.symmetricSuffix') : ''}
          </span>
        </div>
      </div>

      <div data-testid="cp-fidelity-note" style={{ marginTop: 4, whiteSpace: 'normal', overflow: 'visible' }}>
        <FidelityDisclosure fidelity={adbFidelity} zh={zh} compact />
      </div>
    </div>
  )
}
