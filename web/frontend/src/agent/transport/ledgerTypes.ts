/** Core TypeScript interfaces for the Project-level 5-object Engineering Ledger. */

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
export type AirframeTopology =
  | 'conventional'
  | 'canard'
  | 'tailless_flying_wing'
  | 'bwb'
  | 'vtail_ucav'
  | 'tailsitter_wing'
  | 'rotary_wing'
export type VtolMode =
  | 'none_ctol'
  | 'lift_cruise'
  | 'tiltrotor_tiltwing'
  | 'multicopter'
  | 'tailsitter_ducted'
  | 'tailsitter_prop'
  | 'jet_vtol_vectored'
  | 'helicopter'
export type PropulsionArchitecture =
  | 'electric_prop'
  | 'piston_prop'
  | 'turboprop'
  | 'ducted_fan'
  | 'turbofan'
  | 'turbojet'
  | 'turbojet_afterburner'
  | 'hybrid_series'
  | 'hybrid_parallel'
  | 'unpowered'
export type SpeedRegime = 'low_subsonic' | 'high_subsonic_transonic' | 'supersonic'
export type ClosureState = 'verified' | 'stale' | 'fail' | 'unverified' | 'missing_input' | 'ready' | 'not_applicable'

export interface VehicleProfile {
  aircraft_class: VehicleClass
  propulsion_type: VehiclePropulsion
  cruise_mach: number
  airframe_topology?: AirframeTopology | null
  vtol_mode?: VtolMode | null
  propulsion_architecture?: PropulsionArchitecture | null
  speed_regime?: SpeedRegime | null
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
  selected_design_point?: { ws_pa: number; tw: number; feasible?: boolean | null; note?: string | null } | null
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
  energy_wh?: number | null
  fuel_mass_kg?: number | null
  sink_rate_m_s?: number | null
  objective_value?: number | null
  objective_unit?: string | null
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
  propulsion_type?: 'electric' | 'fuel' | 'evtol' | 'hybrid' | 'unpowered'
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
  kind: 'cruise' | 'climb' | 'hover' | 'transition' | 'loiter' | 'dash' | 'descent' | 'reserve'
  tsfc_override_kg_n_hr?: number | null
  afterburner?: boolean
  payload_drop_kg?: number
  counts_toward_range?: boolean | null
}

export interface LedgerMission {
  name: string
  propulsion_type?: 'electric' | 'fuel' | 'evtol' | 'hybrid' | 'unpowered'
  engine_type?: 'jet' | 'turboprop' | 'piston' | null
  segments?: LedgerMissionSegment[]
  energy_available_wh?: number | null
  fuel_available_kg?: number | null
  reserve_fraction?: number
  tsfc_kg_n_hr?: number | null
  bsfc_kg_kw_hr?: number | null
  propulsive_efficiency?: number | null
  hover_disk_loading_pa?: number | null
  figure_of_merit?: number | null
  hover_drivetrain_efficiency?: number | null
  shroud_area_ratio?: number | null
  hover_suckdown_fraction?: number | null
  hover_tsfc_kg_n_hr?: number | null
  afterburner_tsfc_multiplier?: number | null
  hybrid_power_ratio?: number | null
  cl_max?: number | null
  assumption_source?: string | null
}

export interface LedgerMissionClosure {
  status: LedgerStatus
  reason?: string | null
  propulsion_type?: 'electric' | 'fuel' | 'evtol' | 'hybrid' | 'unpowered'
  engine_type?: string | null
  energy_wh?: number | null
  available_after_reserve_wh?: number | null
  margin_wh?: number | null
  fuel_required_kg?: number | null
  fuel_available_after_reserve_kg?: number | null
  fuel_margin_kg?: number | null
  fuel_mass_fraction?: number | null
  range_km?: number | null
  combat_radius_km?: number | null
  outbound_range_km?: number | null
  inbound_range_km?: number | null
  mode_binding?: { hover_mode?: string; cruise_mode?: string; hover_bound?: boolean; cruise_bound?: boolean } | null
  aerosandbox_version?: string
}
