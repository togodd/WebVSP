/** Physics, performance, airfoil, loads, dynamics, and root ProjectLedger interfaces. */
import type {
  LedgerApplicability,
  LedgerBaseline,
  LedgerBuildup,
  LedgerClosureItem,
  LedgerConstraintEnvelope,
  LedgerDesignTreeNode,
  LedgerEvidence,
  LedgerFidelity,
  LedgerLoadCase,
  LedgerMission,
  LedgerMissionClosure,
  LedgerSpec,
  LedgerStatus,
  LedgerTradeoff,
  LedgerWeightBalance,
  ProvenanceTag,
  VehicleProfile,
} from './ledgerTypes'

export interface LedgerAirfoilStudy {
  status: LedgerStatus
  airfoil: string
  condition: { reynolds: number; mach: number; sweep_c4_deg?: number }
  summary: {
    cl_max: number
    alpha_stall_deg: number
    cd_min: number
    cm0: number
    ld_max_2d: number
    mach_crit: number
    mach_dd: number
    cl_max_3d_est: number
    confidence_min: number
  }
  polar?: Array<{ alpha_deg: number; cl: number; cd: number; cm: number; confidence?: number }>
  kulfan_parameters: {
    upper_weights: number[]
    lower_weights: number[]
    TE_thickness: number
    leading_edge_weight: number
  }
  warnings?: string[]
  fidelity?: LedgerFidelity | null
}

export interface LedgerCgPotato {
  status: LedgerStatus
  reason?: string | null
  forward_cg_m?: number | null
  aft_cg_m?: number | null
  cg_travel_m?: number | null
  neutral_point_m?: number | null
  points: Array<{ name: string; mass_kg: number; xcg_m: number; static_margin?: number | null }>
}

export interface LedgerVnEnvelope {
  status: LedgerStatus
  category: string
  speeds_m_s: { V_S1: number; V_S_neg: number; V_A: number; V_C: number; V_D: number }
  load_factors: {
    n_max_maneuver: number
    n_min_maneuver: number
    n_design_pos: number
    n_design_neg: number
    n_ultimate_pos: number
  }
  maneuver_positive: Array<{ v_m_s: number; n: number }>
  maneuver_negative: Array<{ v_m_s: number; n: number }>
  gust_positive: Array<{ v_m_s: number; n: number }>
  gust_negative: Array<{ v_m_s: number; n: number }>
  wing_root_bending?: {
    source: string
    root_bending_moment_coeff?: number
    moment_1g_nm?: number
    moment_limit_nm?: number
    moment_ultimate_nm?: number
    governing_load_factor?: number
    note?: string
  }
  fidelity?: LedgerFidelity | null
}

export interface LedgerLoadsWeight {
  status: LedgerStatus
  reason?: string | null
  class2_weights?: {
    aircraft_class: string
    taxonomy?: Record<string, unknown> | null
    mtow_target_kg: number
    empty_weight_fraction: number
    breakdown_kg: Record<string, number>
    overridden_components?: string[]
    component_overrides_kg?: Record<string, number>
    domain_warnings?: string[]
    fidelity?: LedgerFidelity | null
  } | null
  cg_potato?: LedgerCgPotato | null
  vn_envelope?: LedgerVnEnvelope | null
  inputs_used?: Record<string, unknown> | null
  warnings?: string[]
  fidelity?: LedgerFidelity | null
}

export interface LedgerDynamicMode {
  eigenvalue: [number, number]
  omega_n_rad_s: number
  zeta: number
  period_s?: number | null
  t_half_s?: number | null
  t_double_s?: number | null
  tau_r_s?: number | null
  stable: boolean
  mil_level: number
}

export interface LedgerDynamics {
  status: LedgerStatus
  reason?: string | null
  missing_fields?: string[]
  overall_mil_level?: number
  longitudinal?: { short_period: LedgerDynamicMode; phugoid: LedgerDynamicMode }
  lateral_directional?: { dutch_roll: LedgerDynamicMode; roll: LedgerDynamicMode; spiral: LedgerDynamicMode }
  trim?: {
    status: LedgerStatus
    reason?: string | null
    control_surface?: string
    max_deflection_deg?: number
    peak_abs_deflection_deg?: number
    points?: Array<{
      cg_case: string
      xcg_m: number
      speed_m_s: number
      elevator_deg: number
      within_authority: boolean
    }>
  }
  fidelity?: LedgerFidelity | null
}

export interface LedgerPayloadRangePoint {
  id: 'A' | 'B' | 'C' | 'D'
  label: string
  payload_kg: number
  energy_mass_kg: number
  tow_kg: number
  range_km: number
}

export interface LedgerGliderPolar {
  best_ld: number
  v_best_glide_m_s: number
  sink_at_best_glide_m_s: number
  min_sink_m_s: number
  v_min_sink_m_s: number
  v_stall_m_s: number
  v_ne_m_s: number
  wing_loading_pa: number
  release_altitude_m: number
  still_air_glide_range_km: number
  max_glide_endurance_min: number
  points: Array<{ v_m_s: number; cl: number; cd: number; ld: number; sink_m_s: number }>
  maccready: Array<{ thermal_climb_m_s: number; v_stf_m_s: number; sink_at_stf_m_s: number; avg_xc_speed_m_s: number }>
}

export interface LedgerHelicopterPower {
  rotor_diameter_m: number
  disk_area_m2: number
  disk_loading_pa: number
  rotor_solidity: number
  rotor_tip_speed_m_s: number
  equiv_flat_plate_area_m2: number
  power_sl_kw: number
  p_hover_oge_kw: number
  hover_power_margin: number
  hover_ceiling_oge_m: number
  p_min_kw: number
  v_best_endurance_m_s: number
  v_best_range_m_s: number
  p_best_range_kw: number
  v_max_level_m_s: number
  v_ne_m_s: number
  equivalent_ld_cruise: number
  power_curve: Array<{
    v_m_s: number
    mu: number
    p_induced_kw: number
    p_profile_kw: number
    p_parasite_kw: number
    p_total_kw: number
    p_avail_sl_kw: number
  }>
}

export interface LedgerHybridSummary {
  power_hybridization_hp: number
  energy_hybridization_he: number
  battery_mass_kg: number
  fuel_mass_kg: number
  battery_energy_kwh: number
  fuel_thermal_energy_kwh: number
  electric_only_harmonic_km: number
  fuel_harmonic_km: number
  electric_only_ferry_km: number
  fuel_ferry_km: number
}

export interface LedgerSupersonicSummary {
  fineness_ratio: number
  afterburner_thrust_ratio: number
  cd_wave_peak: number
  cd_wave_cruise: number
  cd_wave_source: ProvenanceTag
  k_induced_cruise: number
  max_dry_mach: number
  max_ab_mach: number
  afterburner_required_in_cruise: boolean
  subsonic_ferry_range_km: number
}

export interface LedgerPerformance {
  status: 'verified' | 'not_applicable' | 'stale'
  snapshot_sha256?: string | null
  configuration_model?: string
  taxonomy?: Record<string, unknown> | null
  regime_analysis?: Record<string, unknown> | null
  reason?: string | null
  applicability: LedgerApplicability
  provenance: Record<string, string>
  fidelity?: LedgerFidelity | null
  inputs_used?: Record<string, number | string>
  glider_polar?: LedgerGliderPolar | null
  helicopter_power?: LedgerHelicopterPower | null
  hybrid_summary?: LedgerHybridSummary | null
  supersonic_summary?: LedgerSupersonicSummary | null
  payload_range?: {
    propulsion_type: string
    ld_cruise: number
    oew_kg: number
    mtow_kg: number
    points: LedgerPayloadRangePoint[]
    harmonic_range_km: number
    ferry_range_km: number
  } | null
  field_performance?: {
    mode: 'ctol' | 'vtol'
    field_altitude_m: number
    obstacle_height_m: number
    hover_tw_ratio?: number
    v_stall_to_m_s: number
    v_lof_m_s: number
    v_approach_m_s: number
    takeoff_ground_roll_m: number | null
    takeoff_total_m: number | null
    landing_ground_roll_m: number
    landing_total_m: number
    balanced_field_factor_applied?: boolean
    note?: string
  } | null
  climb_ceiling?: {
    sea_level_roc_m_s: number
    sea_level_vy_m_s: number
    sea_level_vx_m_s: number
    service_ceiling_roc_criterion_m_s: number
    service_ceiling_m: number
    absolute_ceiling_m: number
    profile: Array<{
      altitude_m: number
      roc_max_m_s: number
      vy_m_s: number
      vx_m_s: number
      time_to_climb_min: number
    }>
  } | null
  flight_envelope?: {
    v_mo_m_s: number
    m_mo: number
    max_level_mach: number
    max_envelope_altitude_m: number
    points: Array<{
      altitude_m: number
      m_stall: number
      m_vmo: number
      m_mmo: number
      m_min_feasible: number | null
      m_max_feasible: number | null
    }>
  } | null
  cost_dapca_iv?: {
    status: 'estimated' | 'not_applicable'
    provenance: ProvenanceTag
    reason?: string
    production_qty?: number
    cpi_factor?: number
    hours?: { engineering: number; tooling: number; manufacturing: number; quality_control: number }
    total_program_usd?: number
    unit_flyaway_usd?: number
    note?: string
  } | null
}

export interface LedgerExternalCurve {
  name: string
  source: string
  x_column: string
  y_column: string
  x_unit: string
  y_unit: string
  row_count: number
  sha256: string
  points?: Array<[number, number]>
}

export interface LedgerBlocker {
  spec_id: string
  name?: string
  status: string
  reason: string
  quantity?: string
  actual?: number | null
  lower?: number | null
  upper?: number | null
  margin?: number | null
  unit?: string
  snapshot_sha256?: string | null
}

export interface LedgerParameterSweepCell {
  x: number
  y: number
  feasible: boolean
  stall_ok?: boolean
  thrust_ok?: boolean
  closure_ok?: boolean
  mtow_kg: number | null
  energy_mass_kg: number | null
  ld_cruise?: number
  tw_required?: number
  cl_cruise?: number
  sref_m2?: number | null
  span_m?: number | null
  sink_rate_m_s?: number | null
  mach?: number | null
}

export interface LedgerParameterSweep {
  status: string
  method: string
  propulsion_type: string
  engine_type?: string | null
  x_param: string
  y_param: string
  x_values: number[]
  y_values: number[]
  grid: LedgerParameterSweepCell[][]
  feasible_count: number
  total_count: number
  best_point: LedgerParameterSweepCell | null
  warnings?: string[]
  fidelity?: LedgerFidelity | null
}

export interface ProjectLedger {
  version: number
  baseline: LedgerBaseline | null
  vehicle_profile?: VehicleProfile | null
  specs: Record<string, LedgerSpec>
  evidence: Record<string, LedgerEvidence>
  mission: LedgerMission | null
  load_cases: LedgerLoadCase[]
  buildup: LedgerBuildup | null
  weight_balance: LedgerWeightBalance | null
  constraint_envelope: LedgerConstraintEnvelope | null
  mission_closure: LedgerMissionClosure | null
  external_curves: LedgerExternalCurve[]
  tradeoff?: LedgerTradeoff | null
  airfoil_studies?: LedgerAirfoilStudy[]
  loads_weight?: LedgerLoadsWeight | null
  dynamics?: LedgerDynamics | null
  performance?: LedgerPerformance | null
  parameter_sweep?: LedgerParameterSweep | null
  design_tree?: LedgerDesignTreeNode[]
  blocking: LedgerBlocker[]
  stale: Array<{ kind: string; spec_id?: string; reason?: string | null }>
  recommendation_blocked: boolean
  applicability?: LedgerApplicability
  closure_checklist?: LedgerClosureItem[]
}
