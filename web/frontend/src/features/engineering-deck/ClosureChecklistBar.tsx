/**
 * C2/C3 Closure Checklist & Vehicle Applicability Strip:
 * - Non-linear, non-blocking DAG status bar across all 8 engineering domains.
 * - Interactive Vehicle Profile selector (aircraft_class, propulsion_type, cruise_mach).
 * - Honest applicability warning banner when a configuration is outside validated scope
 *   (e.g. glider, helicopter, airship, hybrid, supersonic M >= 1.0).
 */
import { useState } from 'react'
import { useAgent } from '../../agent/store'
import type {
  ClosureState,
  VehicleClass,
  VehiclePropulsion,
} from '../../agent/transport/ledgerClient'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { useT, type I18nKey } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'
import type { DeckPanelId } from '../../shell/registry'

const DOMAIN_META: Record<string, { labelKey: I18nKey; tab: DeckPanelId }> = {
  specs: { labelKey: 'deck.closure.domain.specs', tab: 'constraints' },
  mission: { labelKey: 'deck.closure.domain.mission', tab: 'constraints' },
  constraints: { labelKey: 'deck.closure.domain.constraints', tab: 'envelopes' },
  airfoil: { labelKey: 'deck.closure.domain.airfoil', tab: 'envelopes' },
  loads_weight: { labelKey: 'deck.closure.domain.loadsWeight', tab: 'envelopes' },
  dynamics: { labelKey: 'deck.closure.domain.dynamics', tab: 'envelopes' },
  performance: { labelKey: 'deck.closure.domain.performance', tab: 'performance' },
  tradeoff: { labelKey: 'deck.closure.domain.tradeoff', tab: 'envelopes' },
}

const STATE_META: Record<ClosureState, { labelKey: I18nKey; cls: string }> = {
  verified: { labelKey: 'deck.closure.state.verified', cls: 'is-pass' },
  fail: { labelKey: 'deck.closure.state.fail', cls: 'is-fail' },
  unverified: { labelKey: 'deck.closure.state.unverified', cls: 'is-pending' },
  stale: { labelKey: 'deck.closure.state.stale', cls: 'is-pending' },
  missing_input: { labelKey: 'deck.closure.state.missingInput', cls: 'is-neutral' },
  ready: { labelKey: 'deck.closure.state.ready', cls: 'is-ready' },
  not_applicable: { labelKey: 'deck.closure.state.notApplicable', cls: 'is-na' },
}

const VEHICLE_CLASSES: Array<{ value: VehicleClass; labelKey: I18nKey }> = [
  { value: 'ga', labelKey: 'deck.vehicleClass.ga' },
  { value: 'uav', labelKey: 'deck.vehicleClass.uav' },
  { value: 'transport', labelKey: 'deck.vehicleClass.transport' },
  { value: 'evtol', labelKey: 'deck.vehicleClass.evtol' },
  { value: 'glider', labelKey: 'deck.vehicleClass.glider' },
  { value: 'helicopter', labelKey: 'deck.vehicleClass.helicopter' },
  { value: 'supersonic', labelKey: 'deck.vehicleClass.supersonic' },
  { value: 'hybrid', labelKey: 'deck.vehicleClass.hybrid' },
  { value: 'airship', labelKey: 'deck.vehicleClass.airship' },
  { value: 'custom', labelKey: 'deck.vehicleClass.custom' },
]

const PROPULSION_TYPES: Array<{ value: VehiclePropulsion; labelKey: I18nKey }> = [
  { value: 'electric', labelKey: 'deck.propulsion.electric' },
  { value: 'fuel', labelKey: 'deck.propulsion.fuel' },
  { value: 'evtol', labelKey: 'deck.propulsion.evtol' },
  { value: 'unpowered', labelKey: 'deck.propulsion.unpowered' },
  { value: 'hybrid', labelKey: 'deck.propulsion.hybrid' },
  { value: 'other', labelKey: 'deck.propulsion.other' },
]

export function ClosureChecklistBar() {
  const t = useT()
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

  const profKey = `${profClass ?? ''}|${profProp ?? ''}|${profMach ?? ''}`
  const [prevProfKey, setPrevProfKey] = useState(profKey)
  if (profKey !== prevProfKey) {
    setPrevProfKey(profKey)
    if (profClass) setAcClass(profClass)
    if (profProp) setPropType(profProp)
    if (typeof profMach === 'number') setCruiseMach(String(profMach))
  }

  const handleSaveProfile = async () => {
    if (!projectId) return
    const machNum = Number(cruiseMach)
    const archetypeUnchanged = profile?.aircraft_class === acClass && profile?.propulsion_type === propType
    await updateLedger(projectId, {
      vehicle_profile: {
        aircraft_class: acClass,
        propulsion_type: propType,
        cruise_mach: Number.isFinite(machNum) && machNum >= 0 ? Math.min(5, machNum) : 0.18,
        ...(archetypeUnchanged && profile?.airframe_topology ? { airframe_topology: profile.airframe_topology } : {}),
        ...(archetypeUnchanged && profile?.vtol_mode ? { vtol_mode: profile.vtol_mode } : {}),
        ...(archetypeUnchanged && profile?.propulsion_architecture ? { propulsion_architecture: profile.propulsion_architecture } : {}),
        ...(archetypeUnchanged && profile?.speed_regime ? { speed_regime: profile.speed_regime } : {}),
        ...(profile?.notes ? { notes: profile.notes } : {}),
      },
    })
  }

  return (
    <div className="closure-strip" data-testid="closure-checklist-bar">
      <div className="closure-top-row">
        <div className="closure-profile-form">
          <span className="closure-label">{t('deck.closure.vehicleScope')}</span>
          <select
            className="deck-input deck-select"
            data-testid="vehicle-class-select"
            aria-label={t('deck.closure.aircraftClassAria')}
            value={acClass}
            onChange={(e) => setAcClass(e.target.value as VehicleClass)}
          >
            {VEHICLE_CLASSES.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {t(opt.labelKey)}
              </option>
            ))}
          </select>
          <select
            className="deck-input deck-select"
            data-testid="vehicle-propulsion-select"
            aria-label={t('deck.closure.propulsionTypeAria')}
            value={propType}
            onChange={(e) => setPropType(e.target.value as VehiclePropulsion)}
          >
            {PROPULSION_TYPES.map((opt) => (
              <option key={opt.value} value={opt.value}>
                {t(opt.labelKey)}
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
              {t('deck.closure.applyScope')}
            </Button>
          )}
        </div>

        <div className="closure-pills" role="list" aria-label={t('deck.closure.checklistAria')}>
          {checklist.map((item) => {
            const dmeta = DOMAIN_META[item.domain]
            const domainLabel = dmeta ? t(dmeta.labelKey) : item.domain
            const domainTab: DeckPanelId = dmeta?.tab ?? 'constraints'
            const smeta = STATE_META[item.status] ?? STATE_META.ready
            const stateLabel = t(smeta.labelKey)
            return (
              <button
                key={item.domain}
                type="button"
                role="listitem"
                className={`closure-chip ${smeta.cls}`}
                data-testid={`closure-item-${item.domain}`}
                data-status={item.status}
                title={item.reason || `${domainLabel}: ${stateLabel}`}
                onClick={() => setActiveDeckTab(domainTab)}
              >
                <span>{domainLabel}</span>
                <span className="closure-chip-state">{stateLabel}</span>
              </button>
            )
          })}
        </div>
      </div>

      {applicability && !applicability.applicable && (
        <div className="applicability-alert" role="alert" data-testid="applicability-na-banner">
          <strong>{t('deck.closure.outOfScopeTitle')}</strong>
          <span>{applicability.reasons.join(' · ')}</span>
          <span className="applicability-hint">{t('deck.closure.outOfScopeHint')}</span>
        </div>
      )}

      {applicability && applicability.applicable && (applicability.warnings?.length ?? 0) > 0 && (
        <div className="applicability-warn" data-testid="applicability-warn-banner">
          <strong>{t('deck.closure.validityNotice')}</strong>
          <span>{applicability.warnings!.join(' · ')}</span>
        </div>
      )}
    </div>
  )
}
