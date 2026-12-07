/** Typed HTTP transport client for the Project-level 5-object Engineering Ledger. */
import { request } from '../httpClient'

export type LedgerStatus = 'pass' | 'fail' | 'stale' | 'unverified' | 'verified' | 'not_applicable' | 'estimated'
export type ProvenanceTag = 'native_evidence' | 'verified_prior' | 'user_input' | 'explicit_assumption'
export type VehicleClass =
  | 'ga'
  | 'uav'
  | 'transport'
  | 'evtol'
  | 'glider'
  | 'helicopter'
  | 'airship'
  | 'supersonic'
  | 'hybrid'
  | 'custom'
export type VehiclePropulsion = 'electric' | 'fuel' | 'evtol' | 'unpowered' | 'hybrid' | 'other'
export type ClosureState = 'verified' | 'stale' | 'missing_input' | 'ready' | 'not_applicable'

export interface VehicleProfile {
  aircraft_class: VehicleClass
  propulsion_type: VehiclePropulsion
  cruise_mach: number
  notes?: string | null
}

export interface LedgerFidelity {
  domain: string
  title: string
  level: string
  method: string
  regime: string
  assumptions: string[]
  limitations: string[]
  reference?: string
}

export interface LedgerApplicability {
  applicable: boolean
  status?: string
  model_family?: string
  aircraft_class: string
  propulsion_type: string
  cruise_mach?: number
  regime?: string
  reasons: string[]
  warnings?: string[]
  notes?: string[]
  fidelity_boundary?: string
  supported_classes: string[]
  supported_propulsion: string[]
}

export interface LedgerClosureItem {
  domain: string
  status: ClosureState
  reason: string
}

export interface LedgerSpec {
  id: string
  name: string
  quantity: string
  unit: string
  lower?: number | null
  upper?: number | null
  tolerance: number
  hard: boolean
  condition?: Record<string, number>
  geometry_id?: string | null
  source_tag?: ProvenanceTag
}

export interface LedgerEvidence {
  spec_id: string
  status: LedgerStatus
  value?: number | null
  unit?: string
  margins?: Record<string, number>
  reason?: string | null
  stale_reason?: string | null
  snapshot_sha256?: string | null
  dependencies?: string[]
  source?: string | null
}

export interface LedgerBaseline {
  snapshot_ref: string
  snapshot_sha256: string
  workspace_path?: string | null
  model_ref?: string | null
  length_unit: 'm' | 'ft'
  native_configuration?: Record<string, unknown> | null
  des_path?: string | null
  des_sha256?: string | null
  parent_candidate_id?: string | null
  decision_note?: string | null
}

export interface LedgerDesignTreeNode {
  candidate_ref: string
  parent_candidate_id?: string | null
  label?: string | null
  decision_note?: string | null
  snapshot_sha256: string
  length_unit: 'm' | 'ft'
  created_at: string
  metrics?: Record<string, number | string | null>
}

export interface LedgerNodeCompare {
  candidate_a: LedgerDesignTreeNode
  candidate_b: LedgerDesignTreeNode
  same_snapshot: boolean
  deltas: Record<string, { a?: number | null; b?: number | null; delta?: number | null; delta_pct?: number | null }>
}

export interface LedgerLoadCase {
  name: string
  items: Array<{ mass_kg: number; position_m: [number, number, number] }>
}

export interface LedgerBuildup {
  status?: LedgerStatus
  reason?: string | null
  snapshot_sha256: string
  length_unit: 'm' | 'ft'
  sources?: Record<string, string>
  gaps?: Record<string, string>
  reference?: Record<string, number>
  condition?: Record<string, number>
  log10_max_residual?: number | null
  lift?: number | null
  pitching_moment?: number | null
  polar_artifact_ref?: string | null
  history_artifact_ref?: string | null
  adb_artifact_ref?: string | null
  cases_artifact_ref?: string | null
  mass?: {
    mass_kg: number
    cg: [number, number, number]
    length_unit: string
    wetted_area?: number | null
    inertia_unit?: string
    inertia_kg_length2?: Record<string, number>
  } | null
  drag?: { parasite?: number; induced?: number; wave?: number; sub_total?: number; total?: number }
  spanwise?: Array<{
    vortex_sheet: number
    points: number
    cl_max?: number | null
    root_bending_moment_coeff?: number | null
  }>
  spanwise_profile?: Array<{ y: number; eta: number; cl: number; cl_c_cref: number }>
  stability?: { status?: LedgerStatus; reason?: string | null; neutral_point?: number; static_margin_at_aft_cg?: number } | null
  fidelity?: LedgerFidelity | null
}

export interface LedgerWeightBalance {
  status: LedgerStatus
  reason?: string | null
  forward_cg_m?: number | null
  aft_cg_m?: number | null
  neutral_point_m?: number | null
  min_static_margin?: number | null
  cases: Array<{ name: string; mass_kg: number; cg_m: [number, number, number]; static_margin?: number }>
}

export interface LedgerConstraintEnvelope {
  status: LedgerStatus
  reason?: string | null
  method?: string
  aerosandbox_version?: string
  cd0?: number
  priors?: Array<{ id: string; source: string }>
  wing_loading_pa?: number[]
  required_thrust_weight?: number[]
  curves?: Array<{ name: string; cl: number[]; thrust_weight: number[] }>
  assumptions?: { cl_max?: number; thrust_weight_available?: number; induced_factor?: number }
  feasible?: boolean[]
  fidelity?: LedgerFidelity | null
}

export interface LedgerSensitivityRow {
  variable: string
  unit: string
  value: number
  d_mtow_dx: number
  d_energy_wh_dx: number
  d_range_km_dx: number
  elasticity_mtow: number
  elasticity_energy: number
  elasticity_range: number
}

export interface LedgerParetoPoint {
  aspect_ratio: number
  wing_loading_pa: number
  mtow_kg: number
  energy_wh: number
  span_m: number
  sref_m2: number
  cl: number
  cd: number
  ld: number
  tw_required: number
  role?: string
}

export interface LedgerVerifiedCandidate {
  candidate_ref: string
  label: string
  role: string
  geometry_id?: string | null
  snapshot_sha256: string
  adb_artifact_ref?: string | null
  cases_artifact_ref?: string | null
  polar_artifact_ref?: string | null
  status?: LedgerStatus
  native_span?: number | null
  native_sref?: number | null
  native_mass_kg?: number | null
  native_cd0?: number | null
  native_cdi?: number | null
  native_cd_total?: number | null
  native_cl?: number | null
  native_ld?: number | null
  native_static_margin?: number | null
  screening_cd?: number | null
  screening_ld?: number | null
  cd_delta?: number | null
  ld_delta?: number | null
}

export interface LedgerTradeoff {
  status?: LedgerStatus
  method?: string
  propulsion_type?: 'electric' | 'fuel' | 'evtol'
  aerosandbox_version?: string
  assumption_source?: string
  pareto_front?: LedgerParetoPoint[]
  top_candidates?: LedgerParetoPoint[]
  sensitivity?: {
    design_point?: Record<string, number>
    ranked_sensitivities?: LedgerSensitivityRow[]
  }
  rank_flip_assumptions?: Array<{
    variable: string
    elasticity_energy: number
    impact_per_10pct: number
    can_flip_top2_rank: boolean
  }>
  verified_candidates?: LedgerVerifiedCandidate[]
  fidelity?: LedgerFidelity | null
}

export interface LedgerMissionSegment {
  name: string
  altitude_m: number
  speed_m_s: number
  climb_m_s: number
  duration_s: number
  kind: 'cruise' | 'climb' | 'hover' | 'transition'
}

export interface LedgerMission {
  name: string
  propulsion_type?: 'electric' | 'fuel' | 'evtol'
  engine_type?: 'jet' | 'turboprop' | 'piston' | null
  segments?: LedgerMissionSegment[]
  energy_available_wh?: number | null
  fuel_available_kg?: number | null
  reserve_fraction?: number
  tsfc_kg_n_hr?: number | null
  bsfc_kg_kw_hr?: number | null
  propulsive_efficiency?: number | null
  cl_max?: number | null
  assumption_source?: string | null
}

export interface LedgerMissionClosure {
  status: LedgerStatus
  reason?: string | null
  propulsion_type?: 'electric' | 'fuel' | 'evtol'
  engine_type?: string | null
  energy_wh?: number | null
  available_after_reserve_wh?: number | null
  margin_wh?: number | null
  fuel_required_kg?: number | null
  fuel_available_after_reserve_kg?: number | null
  fuel_margin_kg?: number | null
  fuel_mass_fraction?: number | null
  range_km?: number | null
  mode_binding?: { hover_mode?: string; cruise_mode?: string; hover_bound?: boolean; cruise_bound?: boolean } | null
  aerosandbox_version?: string
}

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
    mtow_target_kg: number
    empty_weight_fraction: number
    breakdown_kg: Record<string, number>
    domain_warnings?: string[]
    fidelity?: LedgerFidelity | null
  } | null
  cg_potato?: LedgerCgPotato | null
  vn_envelope?: LedgerVnEnvelope | null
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
  configuration_model?: string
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
  design_tree?: LedgerDesignTreeNode[]
  blocking: LedgerBlocker[]
  stale: Array<{ kind: string; spec_id?: string; reason?: string | null }>
  recommendation_blocked: boolean
  applicability?: LedgerApplicability
  closure_checklist?: LedgerClosureItem[]
}

function postJson<T>(path: string, projectId: string, body: Record<string, unknown>): Promise<T> {
  return request<T>(`${path}?project_id=${encodeURIComponent(projectId)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  })
}

export const ledgerClient = {
  get: (projectId: string) =>
    request<ProjectLedger>(`/api/agent3/ledger?project_id=${encodeURIComponent(projectId)}`),
  update: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/update', projectId, body),
  buildup: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/buildup', projectId, body),
  screen: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/screen', projectId, body),
  tradeoff: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/tradeoff', projectId, body),
  airfoil: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/airfoil', projectId, body),
  loadsWeight: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/loads-weight', projectId, body),
  dynamics: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/dynamics', projectId, body),
  performance: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/performance', projectId, body),
  bind: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/bind', projectId, body),
  importCsv: (projectId: string, body: Record<string, unknown>) =>
    postJson<ProjectLedger>('/api/agent3/ledger/external-csv', projectId, body),
  rollback: (projectId: string, candidateRef: string, decisionNote?: string) =>
    postJson<ProjectLedger>('/api/agent3/ledger/rollback', projectId, {
      candidate_ref: candidateRef,
      ...(decisionNote ? { decision_note: decisionNote } : {}),
    }),
  compareNodes: (projectId: string, candidateA: string, candidateB: string) =>
    request<LedgerNodeCompare>(
      `/api/agent3/ledger/compare?project_id=${encodeURIComponent(projectId)}&candidate_a=${encodeURIComponent(candidateA)}&candidate_b=${encodeURIComponent(candidateB)}`,
    ),
  reviewPackageUrl: (projectId: string) =>
    `/api/agent3/projects/${encodeURIComponent(projectId)}/review-package`,
}
