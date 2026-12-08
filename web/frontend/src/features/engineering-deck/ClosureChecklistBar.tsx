/**
 * C2/C3 Closure Checklist & Vehicle Applicability Strip:
 * - Non-linear, non-blocking DAG status bar across all 8 engineering domains.
 * - Interactive Vehicle Profile selector (aircraft_class, propulsion_type, cruise_mach).
 * - Honest applicability warning banner when a configuration is outside validated scope
 *   (e.g. glider, helicopter, airship, hybrid, supersonic M >= 1.0).
 */
import { useEffect, useState } from 'react'
import { useAgent } from '../../agent/store'
import type {
  ClosureState,
  VehicleClass,
  VehiclePropulsion,
} from '../../agent/transport/ledgerClient'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { useLocale } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'
import type { DeckPanelId } from '../../shell/registry'

const DOMAIN_META: Record<string, { zh: string; en: string; tab: DeckPanelId }> = {
  specs: { zh: '需求指标', en: 'Specs', tab: 'constraints' },
  mission: { zh: '任务剖面', en: 'Mission', tab: 'constraints' },
  constraints: { zh: '约束包线', en: 'Constraints', tab: 'envelopes' },
  airfoil: { zh: '翼型2D', en: 'Airfoil', tab: 'envelopes' },
  loads_weight: { zh: '重量/V-n', en: 'Weights/V-n', tab: 'envelopes' },
  dynamics: { zh: '动态模态', en: 'Dynamics', tab: 'envelopes' },
  performance: { zh: '性能包线', en: 'Performance', tab: 'performance' },
  tradeoff: { zh: 'Pareto权衡', en: 'Tradeoff', tab: 'envelopes' },
}

const STATE_META: Record<ClosureState, { zh: string; en: string; cls: string }> = {
  verified: { zh: '已验证', en: 'Verified', cls: 'is-pass' },
  fail: { zh: '未通过', en: 'Failed', cls: 'is-fail' },
  unverified: { zh: '未验证', en: 'Unverified', cls: 'is-pending' },
  stale: { zh: '待重算', en: 'Stale', cls: 'is-pending' },
  missing_input: { zh: '缺输入', en: 'Missing', cls: 'is-neutral' },
  ready: { zh: '可运行', en: 'Ready', cls: 'is-ready' },
  not_applicable: { zh: '不适用', en: 'N/A', cls: 'is-na' },
}

const VEHICLE_CLASSES: Array<{ value: VehicleClass; zh: string; en: string }> = [
  { value: 'ga', zh: '通航固定翼 (GA)', en: 'General Aviation (GA)' },
  { value: 'uav', zh: '固定翼无人机 (UAV)', en: 'Fixed-Wing UAV' },
  { value: 'transport', zh: '亚音速运输机 (Transport)', en: 'Subsonic Transport' },
  { value: 'evtol', zh: '电动垂直起降 (eVTOL)', en: 'eVTOL' },
  { value: 'glider', zh: '无动力滑翔机 (Glider · C4)', en: 'Unpowered Glider (C4)' },
  { value: 'helicopter', zh: '直升机/旋翼 (Helicopter · C4)', en: 'Helicopter / Rotorcraft (C4)' },
  { value: 'supersonic', zh: '超音速固定翼 (Supersonic · C4)', en: 'Supersonic Fixed-Wing (C4)' },
  { value: 'hybrid', zh: '油电混动固定翼 (Hybrid · C4)', en: 'Hybrid-Electric Fixed-Wing (C4)' },
  { value: 'airship', zh: '飞艇 (Airship · 边界外)', en: 'Airship (Out of Scope)' },
  { value: 'custom', zh: '自定义 (Custom · 边界外)', en: 'Custom (Out of Scope)' },
]

const PROPULSION_TYPES: Array<{ value: VehiclePropulsion; zh: string; en: string }> = [
  { value: 'electric', zh: '纯电 (Electric)', en: 'Electric' },
  { value: 'fuel', zh: '燃油 (Fuel)', en: 'Fuel' },
  { value: 'evtol', zh: '电驱垂起 (eVTOL)', en: 'eVTOL' },
  { value: 'unpowered', zh: '无动力 (Unpowered)', en: 'Unpowered' },
  { value: 'hybrid', zh: '油电混动 (Hybrid)', en: 'Hybrid' },
  { value: 'other', zh: '其他 (Other)', en: 'Other' },
]

export function ClosureChecklistBar() {
  const zh = useLocale((s) => s.locale === 'zh')
  const projectId = useAgent((s) => s.projectId)
  const ledger = useLedgerStore((s) => s.ledger)
  const saving = useLedgerStore((s) => s.saving)
  const updateLedger = useLedgerStore((s) => s.updateLedger)
  const setActiveDeckTab = useLayoutStore((s) => s.setActiveDeckTab)

  const profile = ledger?.vehicle_profile
  const applicability = ledger?.applicability
  const checklist = ledger?.closure_checklist ?? []

  const [acClass, setAcClass] = useState<VehicleClass>(profile?.aircraft_class ?? 'ga')
  const [propType, setPropType] = useState<VehiclePropulsion>(profile?.propulsion_type ?? 'electric')
  const [cruiseMach, setCruiseMach] = useState<string>(String(profile?.cruise_mach ?? 0.18))

  const profClass = profile?.aircraft_class
  const profProp = profile?.propulsion_type
  const profMach = profile?.cruise_mach

  useEffect(() => {
    if (profClass) setAcClass(profClass)
    if (profProp) setPropType(profProp)
    if (typeof profMach === 'number') setCruiseMach(String(profMach))
  }, [profClass, profProp, profMach])

  const handleSaveProfile = async () => {
    if (!projectId) return
    const machNum = Number(cruiseMach)
    await updateLedger(projectId, {
      vehicle_profile: {
        aircraft_class: acClass,
        propulsion_type: propType,
        cruise_mach: Number.isFinite(machNum) && machNum >= 0 ? Math.min(5, machNum) : 0.18,
      },
    })
  }

  return (
    <div className="closure-strip" data-testid="closure-checklist-bar">
      <div className="closure-top-row">
        <div className="closure-profile-form">
          <span className="closure-label">{zh ? '构型适用域' : 'Vehicle Scope'}</span>
          <select
            className="deck-input deck-select"
            data-testid="vehicle-class-select"
            aria-label={zh ? '飞行器构型分类' : 'Aircraft class'}
            value={acClass}
            onChange={(e) => setAcClass(e.target.value as VehicleClass)}
          >
            {VEHICLE_CLASSES.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {zh ? opt.zh : opt.en}
              </option>
            ))}
          </select>
          <select
            className="deck-input deck-select"
            data-testid="vehicle-propulsion-select"
            aria-label={zh ? '动力体制' : 'Propulsion type'}
            value={propType}
            onChange={(e) => setPropType(e.target.value as VehiclePropulsion)}
          >
            {PROPULSION_TYPES.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {zh ? opt.zh : opt.en}
              </option>
            ))}
          </select>
          <label className="closure-mach-field">
            <span>M</span>
            <input
              type="number"
              step="0.05"
              min="0"
              max="5"
              className="deck-input deck-num-xs"
              data-testid="vehicle-mach-input"
              value={cruiseMach}
              onChange={(e) => setCruiseMach(e.target.value)}
            />
          </label>
          {projectId && (
            <Button
              size="xs"
              variant="ghost"
              disabled={saving}
              data-testid="vehicle-profile-save"
              onClick={() => void handleSaveProfile()}
            >
              {zh ? '应用构型' : 'Apply Scope'}
            </Button>
          )}
        </div>

        <div className="closure-pills" role="list" aria-label={zh ? '工程闭环检查清单' : 'Engineering closure checklist'}>
          {checklist.map((item) => {
            const dmeta = DOMAIN_META[item.domain] ?? { zh: item.domain, en: item.domain, tab: 'constraints' }
            const smeta = STATE_META[item.status] ?? STATE_META.ready
            return (
              <button
                key={item.domain}
                type="button"
                role="listitem"
                className={`closure-chip ${smeta.cls}`}
                data-testid={`closure-item-${item.domain}`}
                data-status={item.status}
                title={item.reason || `${zh ? dmeta.zh : dmeta.en}: ${zh ? smeta.zh : smeta.en}`}
                onClick={() => setActiveDeckTab(dmeta.tab)}
              >
                <span>{zh ? dmeta.zh : dmeta.en}</span>
                <span className="closure-chip-state">{zh ? smeta.zh : smeta.en}</span>
              </button>
            )
          })}
        </div>
      </div>

      {applicability && !applicability.applicable && (
        <div className="applicability-alert" role="alert" data-testid="applicability-na-banner">
          <strong>
            {zh
              ? '超出概念模型适用域（诚实标注不适用，不编造近似值）：'
              : 'Outside Conceptual Model Scope (Marked Not Applicable — no fabricated estimates): '}
          </strong>
          <span>{applicability.reasons.join(' · ')}</span>
          <span className="applicability-hint">
            {zh
              ? '（OpenVSP 3D 几何建模、VSPAERO 原生流场/气动分析及 2D 翼型模块仍可独立使用）'
              : ' (OpenVSP 3D CAD, native VSPAERO aerodynamics, and 2D airfoil tools remain available.)'}
          </span>
        </div>
      )}

      {applicability && applicability.applicable && (applicability.warnings?.length ?? 0) > 0 && (
        <div className="applicability-warn" data-testid="applicability-warn-banner">
          <strong>{zh ? '边界提示：' : 'Validity Notice: '}</strong>
          <span>{applicability.warnings!.join(' · ')}</span>
        </div>
      )}
    </div>
  )
}
