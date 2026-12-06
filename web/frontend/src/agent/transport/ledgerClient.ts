/** Typed HTTP transport client for the Project-level 5-object Engineering Ledger. */
import { request } from '../httpClient'

export type LedgerStatus = 'pass' | 'fail' | 'stale' | 'unverified'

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
  kulfan_parameters: {
    upper_weights: number[]
    lower_weights: number[]
    TE_thickness: number
    leading_edge_weight: number
  }
  warnings?: string[]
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
  } | null
  cg_potato?: LedgerCgPotato | null
  vn_envelope?: LedgerVnEnvelope | null
  warnings?: string[]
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
  specs: Record<string, LedgerSpec>
  evidence: Record<string, LedgerEvidence>
  mission: { name: string; propulsion_type?: string; segments?: unknown[]; energy_available_wh?: number | null; fuel_available_kg?: number | null; reserve_fraction?: number } | null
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
  design_tree?: LedgerDesignTreeNode[]
  blocking: LedgerBlocker[]
  stale: Array<{ kind: string; spec_id?: string; reason?: string | null }>
  recommendation_blocked: boolean
}

export const ledgerClient = {
  get: (projectId: string) =>
    request<ProjectLedger>(`/api/agent3/ledger?project_id=${encodeURIComponent(projectId)}`),
  rollback: (projectId: string, candidateRef: string, decisionNote?: string) =>
    request<ProjectLedger>(`/api/agent3/ledger/rollback?project_id=${encodeURIComponent(projectId)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        candidate_ref: candidateRef,
        ...(decisionNote ? { decision_note: decisionNote } : {}),
      }),
    }),
  compareNodes: (projectId: string, candidateA: string, candidateB: string) =>
    request<LedgerNodeCompare>(
      `/api/agent3/ledger/compare?project_id=${encodeURIComponent(projectId)}&candidate_a=${encodeURIComponent(candidateA)}&candidate_b=${encodeURIComponent(candidateB)}`,
    ),
  reviewPackageUrl: (projectId: string) =>
    `/api/agent3/projects/${encodeURIComponent(projectId)}/review-package`,
}
