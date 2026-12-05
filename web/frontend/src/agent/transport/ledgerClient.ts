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
  mass?: { mass_kg: number; cg: [number, number, number]; length_unit: string; wetted_area?: number | null } | null
  drag?: { parasite?: number; induced?: number; wave?: number; sub_total?: number; total?: number }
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
  energy_wh?: number | null
  available_after_reserve_wh?: number | null
  margin_wh?: number | null
  aerosandbox_version?: string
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

export interface ProjectLedger {
  version: number
  baseline: LedgerBaseline | null
  specs: Record<string, LedgerSpec>
  evidence: Record<string, LedgerEvidence>
  mission: { name: string; segments?: unknown[]; energy_available_wh?: number | null; reserve_fraction?: number } | null
  load_cases: LedgerLoadCase[]
  buildup: LedgerBuildup | null
  weight_balance: LedgerWeightBalance | null
  constraint_envelope: LedgerConstraintEnvelope | null
  mission_closure: LedgerMissionClosure | null
  external_curves: LedgerExternalCurve[]
  tradeoff?: LedgerTradeoff | null
  blocking: Array<{ spec_id: string; name?: string; status: string; reason: string }>
  stale: Array<{ kind: string; spec_id?: string; reason?: string | null }>
  recommendation_blocked: boolean
}

export const ledgerClient = {
  get: (projectId: string) =>
    request<ProjectLedger>(`/api/agent3/ledger?project_id=${encodeURIComponent(projectId)}`),
}
