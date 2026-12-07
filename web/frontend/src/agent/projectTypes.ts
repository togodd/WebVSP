/** Project evidence displayed by EngineeringInspector. */
export interface Quantity {
  value: number
  unit: string
  normalized_value: number
  normalized_unit: string
  source: string
  confidence: string
  status: string
}

export interface Requirements {
  mission: {
    cruise_speed?: Quantity | null
    max_speed?: Quantity | null
    endurance?: Quantity | null
    range?: Quantity | null
    cruise_altitude?: Quantity | null
    payload_mass?: Quantity | null
  }
  aircraft: {
    mtow?: Quantity | null
    layout?: string | null
    wingspan_limit?: Quantity | null
    takeoff_mode?: string | null
    landing_mode?: string | null
  }
  propulsion: {
    type: string
    power?: Quantity | null
    battery_mass?: Quantity | null
    fuel_mass?: Quantity | null
    propeller_efficiency?: number | null
  }
}

export interface Concept {
  id: string
  name: string
  layout: string
  propulsion: string
  advantages: string[]
  risks: string[]
  screening: {
    estimated_mass_kg?: number | null
    wing_area_m2?: number | null
    aspect_ratio?: number | null
    stall_speed_mps?: number | null
    cruise_power_w?: number | null
    endurance_h?: number | null
  }
}

export interface Project {
  id: string
  name: string
  description?: string
  stage: string
  status: string
  unit_system?: 'si' | 'imperial'
  created_at?: string
  updated_at?: string
  current_revision_id: string | null
}

export interface ConstraintStatus {
  name: string
  expression: string
  severity?: 'hard' | 'soft'
  basis?: string
  status: 'satisfied' | 'violated' | 'inconclusive' | 'not_applicable'
  measured: number | null
  limit: number | null
  unit: string | null
}

export interface SizingResult {
  concept_id: string
  layout: string
  propulsion: string
  wing_area_m2: number
  span_m: number
  aspect_ratio: number
  mean_chord_m: number
  wing_loading_n_m2: number
  stall_speed_mps: number
  cruise_speed_mps: number
  cruise_power_w: number
  lift_to_drag: number
  energy_wh: number
  endurance_h: number
  range_km: number
  mass: {
    structure_kg: number
    propulsion_kg: number
    energy_storage_kg: number
    avionics_kg: number
    payload_kg: number
    total_kg: number
    closure_error_kg: number
    closure_error_fraction: number
    spare_kg?: number | null
  }
  constraints: ConstraintStatus[]
  warnings: string[]
}

export interface ConceptComparison {
  candidates: { id: string; name: string; layout: string; propulsion: string; rationale: string }[]
  results: SizingResult[]
  recommended_id: string | null
  recommendation_reason: string
  warnings: string[]
}

export interface PerformanceResult {
  cruise_speed_mps: number
  required_cl: number
  matched_alpha_deg: number | null
  lift_to_drag: number | null
  cd: number | null
  cruise_power_w: number | null
  thrust_n: number | null
  energy_available_wh: number | null
  endurance_h: number | null
  range_km: number | null
  stall_speed_mps: number | null
  constraints: ConstraintStatus[]
  warnings: string[]
}

export interface ConstraintRow {
  source: 'sizing' | 'aero' | 'performance'
  name: string
  expression: string
  status: 'satisfied' | 'violated' | 'inconclusive' | 'not_applicable'
  measured: number | null
  limit: number | null
  unit: string | null
  severity: string
}

export interface ConstraintSummary {
  items: ConstraintRow[]
  blocking: ConstraintRow[]
  ready_to_freeze: boolean
}

export interface ProjectState {
  project: Project
  requirements: Requirements | null
  concepts: Concept[]
  comparison: ConceptComparison | null
  sizing: SizingResult | null
  performance: PerformanceResult | null
  constraints_summary: ConstraintSummary | null
  revisions: { id: string; status: string; reason: string }[]
  events: { at: string; stage: string; message: string }[]
  tool_executions: { execution_id: string; tool_name: string; api_calls: string[] }[]
}
