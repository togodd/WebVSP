import type { GeometrySummary, PartSummary, VehicleSummary } from './inspectionSummary'
import type { WorkerFailure } from './workerErrors'
import type { WingPlanform } from '../wingPlanform'

export interface IsolatedSweepConditions {
  alpha_start_deg: number
  alpha_end_deg: number
  alpha_points: number
}

export type SweepSettings = Partial<
  Record<
    | 'MachStart'
    | 'BetaStart'
    | 'ReCref'
    | 'Vinf'
    | 'Rho'
    | 'Sref'
    | 'bref'
    | 'cref'
    | 'Xcg'
    | 'Ycg'
    | 'Zcg'
    | 'WakeNumIter'
    | 'RefFlag'
    | 'GeomSet'
    | 'ThinGeomSet',
    number
  >
>

export interface IsolatedSweepResult {
  geometry_diagnostic?: Record<string, unknown>
  configuration?: Record<string, unknown>
  snapshotSha256: string
  modelName: string
  solver: {
    exitCode: 0
    args: string[]
    setup: string
    version: string
    meshSha256: string
  }
  /** Solver reference dimensions and moment center in OpenVSP model units. */
  reference: {
    sref: number
    bref: number
    cref: number
    xcg: number
    ycg: number
    zcg: number
  }
  cases: {
    alpha_deg: number
    beta_deg: number
    mach: number
    reynolds: number
    cl: number
    cd: number
    cdi?: number
    cdi_wake?: number
    /** Native CMytot about the reference center, positive nose-up and normalized by q*Sref*Cref. */
    cmy: number
    cfx?: number
    cfy?: number
    cfz?: number
    cmx?: number
    cmz?: number
    ld: number
    log10_l2_residual: number
    log10_max_residual: number
    /** Present when this case diverged: the coefficients are not usable. */
    invalid?: string
    wake_iteration: number
    history_id: string
    force_recalculated?: boolean
    convergence_reynolds?: number
  }[]
  rootId: string
  geometryInputs: Record<string, number | string>
  sweepInputs: Record<string, number | string>
  spanwise_loads?: SpanwiseLoadEntry[]
  products?: { name: string; bytes: Uint8Array<ArrayBuffer>; sha256: string }[]
}

export interface SpanwiseSurfaceSummary {
  vortex_sheet: number
  points: number
  y_min: number | null
  y_max: number | null
  eta_min: number | null
  eta_max: number | null
  cl_min: number | null
  cl_max: number | null
  cd_min: number | null
  cd_max: number | null
  cmy_min: number | null
  cmy_max: number | null
  cl_c_cref_max: number | null
  root_bending_moment_coeff: number | null
}

export interface SpanwiseLoadEntry {
  id: string
  alpha_deg: number | null
  beta_deg: number | null
  mach: number | null
  fields: Record<string, unknown>
  surfaces: SpanwiseSurfaceSummary[]
}

export interface StabilityControlSurfaceDerivative {
  index: number
  id: string | null
  name: string
  CL_d: number | null
  CD_d: number | null
  CS_d: number | null
  CMm_d: number | null
  CMl_d: number | null
  CMn_d: number | null
  CFx_d: number | null
  CFy_d: number | null
  CFz_d: number | null
  CMx_d: number | null
  CMy_d: number | null
  CMz_d: number | null
}

export interface StabilityDerivatives {
  static: Record<string, number | null>
  damping: Record<string, number | null>
  control_surfaces: StabilityControlSurfaceDerivative[]
}

export interface IsolatedStabilityResult {
  geometry_diagnostic?: Record<string, unknown>
  configuration?: Record<string, unknown>
  convergence: { history_id: string; max_log10_residual: number }[]
  snapshot_sha256: string
  native_analysis: 'VSPAEROSweep'
  stability: { id: string; fields: Record<string, unknown>; derivatives?: StabilityDerivatives }[]
  solver: IsolatedSweepResult['solver']
  geometry_inputs: Record<string, string | number>
  sweep_inputs: Record<string, string | number>
  products: NonNullable<IsolatedSweepResult['products']>
}

export type DesignTarget = { geometry_id: string } | { ref: string } | { name: string }
export type DesignStation = { surface_index: number; section_index: number }
export type AirfoilProfile =
  | { family: 'naca4'; code: string }
  | { family: 'naca5'; code: string }
  | { family: 'six_series'; series: '63' | '64' | '65' | '66' | '67' | '63A' | '64A' | '65A'; thickness_ratio: number; ideal_cl: number; a: number }
  | { family: 'cst'; upper: number[]; lower: number[] }
  | { family: 'biconvex' | 'wedge'; thickness_ratio: number }
  | { family: 'coordinates'; data: string }
  | { family: 'naca4_modified'; thickness_ratio: number; camber: number; camber_location: number; thickness_location: number; leading_edge_radius_index: number }
  | { family: 'naca5_modified'; thickness_ratio: number; ideal_cl: number; camber_location: number; thickness_location: number; leading_edge_radius_index: number }
  | { family: 'one_six_series'; thickness_ratio: number; ideal_cl: number }
  | { family: 'vkt'; epsilon: number; kappa: number; tau_deg: number }
export type DesignOperation =
  | { kind: 'set_driver_group'; target: DesignTarget; section_index: number; drivers: number[] }
  | { kind: 'rescale_wing'; target: DesignTarget; projected_span: number; area?: number }
  | { kind: 'add_geometry_analysis'; primary: DesignTarget; secondary: DesignTarget }
  | { kind: 'add_fea_struct'; target: DesignTarget; surface_index: number; skin: boolean }
  | { kind: 'add_fea_part'; target: DesignTarget; structure_index: number; part_type: number }
  | { kind: 'configure_actuator_disk'; target: DesignTarget; diameter: number; rpm: number; ct: number; cp: number }
  | { kind: 'batch_set_parameters'; target: DesignTarget; values: { parameter_ref: string; value: number }[] }
  | { kind: 'set_geom_set'; target: DesignTarget; set_index?: number; enabled: boolean; name?: string }
  | { kind: 'set_mass_props'; target: DesignTarget; properties: Partial<Record<'Density' | 'Mass_Area' | 'Shell_Flag' | 'PointMass' | 'CGx' | 'CGy' | 'CGz' | 'Ixx' | 'Iyy' | 'Izz' | 'Ixy' | 'Ixz' | 'Iyz', number>> }
  | { kind: 'transform_geometry'; target: DesignTarget; translation?: [number, number, number]; rotation_deg?: [number, number, number] }
  | { kind: 'add_parm_link'; source: string; destination: string; scale: number; offset: number }
  | { kind: 'add_control_surface'; target: DesignTarget; name: string; surface_index: number; u_start: number; u_end: number; chord_fraction: number; deflection_mode?: 'symmetric' | 'antisymmetric' | 'custom'; gains?: number[] }
  | { kind: 'set_container_parameter'; container_id?: string; container_name?: string; parameter: { parameter_ref: string } | { name: string; group?: string }; value: number }
  | {
      kind: 'add_geometry'
      ref: string
      type: string
      name?: string
      parent?: DesignTarget
    }
  | {
      kind: 'set_parameter'
      target?: DesignTarget
      section?: DesignStation
      parameter: { parameter_ref: string } | { name: string; group?: string }
      value: number
      /** Resolved by the page against the current value; exactly one of these is given. */
      delta?: number
      delta_percent?: number
    }
  | {
      kind: 'set_airfoil'
      target: DesignTarget
      section: DesignStation
      naca4?: string
      profile?: AirfoilProfile
    }
  | {
      kind: 'add_section'
      target: DesignTarget
      section?: { surface_index: number; section_index?: number }
      shape?: number
      index?: number
    }
  | { kind: 'rename_geometry'; target: DesignTarget; name: string }
  | {
      kind: 'reparent_geometry'
      target: DesignTarget
      parent: DesignTarget | null
    }
  | { kind: 'delete_geometry'; target: DesignTarget }
  | { kind: 'vspaero_auto_group' }
  | { kind: 'vspaero_group_name'; index: number; name: string }
  | { kind: 'vspaero_add_all'; index: number }
  | { kind: 'vspaero_ref_wing'; target: DesignTarget }
  | { kind: 'delete_section'; target: DesignTarget; section: DesignStation }
  | {
      kind: 'set_section_shape'
      target: DesignTarget
      section: DesignStation
      shape: number
    }

export interface DesignReadback {
  kind: DesignOperation['kind']
  /** Absent for operations that touch no geometry (VSPAERO grouping). */
  geometry_id?: string
  container_id?: string
  container_name?: string
  ref?: string
  type?: string
  name?: string
  section_id?: string
  /** Exact station used, including conservative inference for a single-panel WING. */
  resolved_section?: DesignStation
  section_resolution?: 'explicit' | 'group_suffix' | 'single_wing_panel' | 'ghost_panel_redirect'
  naca4?: string
  details?: Record<string, unknown>
  parameters?: {
    parameter_ref: string
    name: string
    previous: number
    actual: number
    requested?: number
    recomputed?: boolean
  }[]
}

export interface IsolatedDesignResult {
  bytes: Uint8Array<ArrayBuffer>
  snapshotSha256: string
  readback: DesignReadback[]
  geometryCount: number
  /** Parameters whose requested value already matched: a retry cannot change anything. */
  already_at_value?: string[]
  /** Engineering sanity notes: shapes that are probably not what was intended. */
  warnings?: string[]
  /** Projected wing measurements from the native tessellation, not a requirement check. */
  planform?: Array<{ id: string; name: string } & WingPlanform>
  /** Final whole-wing native totals, read by exact name after all operations. */
  totals?: Array<{ id: string; name: string; totals: Record<string, number> }>
  /** Values a later operation or driver rewrote after they were set. */
  changed_after_write?: {
    name: string
    requested: number
    effective: number | null
  }[]
  changed_after_write_airfoil?: {
    geometry_id: string
    section_index: number
    effective_shape: number
  }[]
  /** Post-update AdvLink outputs (with pre-edit values) for parity with Native Sidecar. */
  adv_link_readback?: Array<{
    link: string
    var: string
    parameter_ref: string
    container_id: string
    container_name: string
    group: string
    name: string
    previous?: number | null
    value: number | null
  }>
  /** Native configuration counts (including AdvLinks) for parity with Native Sidecar. */
  configuration_counts?: { geoms?: number; adv_links?: number; var_preset_groups?: number; modes?: number }
  /** Native tessellation, when the caller asked to display the candidate. */
  meshes?: ArrayBuffer[]
  /** Per-geom mapping for the tessellation above. */
  geometry_meshes?: IsolatedGeometryMesh[]
}

export interface DesignInspection {
  container_id?: string
  container_name?: string
  geometry_id?: string
  section?: DesignStation
  parameter_query?: string
  parameter_names?: string[]
  /** Read several parts in one call; the answer is `parts`. */
  geometry_ids?: string[]
  include?: string[]
  include_analysis_settings?: boolean
  offset: number
  limit: number
}

export type DesignGeometry = {
  id: string
  type: string
  name: string
  parent: string | null
  /** Model-space origin, so a caller can check where a part actually sits. */
  origin?: [number, number, number]
}
export type DesignParameter = {
  id: string
  name: string
  groupName: string
  group: string
  container: string
  active: boolean
  lower: number | null
  upper: number | null
  value: number | null
  type: number
}
export type DesignSurface = { id: string; xsecs: string[] }
export type DesignParmLink = { id: string; source: string; target: string; scale: number; offset: number }
export interface IsolatedDesignInspection {
  snapshot_sha256: string
  container_id?: string
  container_name?: string
  /** Batch read: several parts in one call, each with its drivers and bounding box. */
  parts?: Array<{
    geometry: DesignGeometry
    surfaces: DesignSurface[]
    drivers?: DesignParameter[]
    bbox?: { min: number[]; max: number[] }
    bbox_missing?: boolean
  }>
  geometries?: (DesignGeometry & { summary?: PartSummary })[]
  semantic_summary?: GeometrySummary
  vehicle_summary?: VehicleSummary
  missing?: string[]
  surfaces?: DesignSurface[]
  geometry?: DesignGeometry
  section_id?: string
  parameters?: DesignParameter[]
  /** Names that matched more than one parameter (for example one Sweep per panel). */
  ambiguous_parameter_names?: string[]
  /** Requested names that the native catalogue does not contain. */
  unmatched_parameter_names?: string[]
  analysis_settings?: DesignParameter[]
  /** Native named-set membership when include=["sets"] asked for it. */
  sets?: Array<{ index: number; name: string; geometry_ids: string[] }>
  links?: DesignParmLink[]
  fleet?: Array<{
    id: string
    name: string
    type: string
    origin?: number[]
    totals?: Record<string, number>
  }>
  total: number
  next_offset: number | null
}

export interface IsolatedGeometryMesh {
  geom_id: string
  name: string
  type: string
  mesh_index: number
}

export interface IsolatedDesignPreview {
  snapshotSha256: string
  meshes: ArrayBuffer[]
  geometry_meshes: IsolatedGeometryMesh[]
  control_outlines: { geometry_id: string; subsurface_id: string; name: string; segments: [number,number,number][] }[]
  warnings: string[]
}

export interface IsolatedBlankBase {
  bytes: Uint8Array<ArrayBuffer>
  snapshotSha256: string
  geometry_count: number
  geometry_types: string[]
}

export interface IsolatedPythonResult extends IsolatedBlankBase {
  solver_launches: number
  stdout: string
  value: string
  profile?: import('../../python/pythonSession').ConsoleProfile
  geometries: DesignGeometry[]
  model_summary?: unknown
  summary_error?: string
}

export interface CompMassOptions {
  length_unit: 'm' | 'ft' | 'native'
  mass_mode?: 'stored' | 'effective_solid'
  stored_mass_unit?: 'kg' | 'lbm'
  /** Native squared length units; supplied explicitly, never guessed from tessellation. */
  reference_area?: number
  densities_kg_m3?: Record<string, number>
  slices?: number
  geom_set?: number
  half_mesh?: boolean
  slice_dir?: 0 | 1 | 2
}
export interface MassComponentEntry {
  name: string
  geom_id: string
  mass_kg: number
  cg: [number, number, number]
  volume: number
  inertia_kg_length2: Record<'Ixx' | 'Iyy' | 'Izz' | 'Ixy' | 'Ixz' | 'Iyz', number>
}

export interface IsolatedCompMass {
  snapshot_sha256: string
  length_unit: CompMassOptions['length_unit']
  components: Array<{ name: string; wet_area: number; theoretical_area: number; wet_volume: number; theoretical_volume: number }>
  totals: { wet_area: number; theoretical_area: number; wet_volume: number; theoretical_volume: number }
  mass_properties: null | {
    mass_kg: number
    cg: number[]
    total_volume: number
    length_unit: CompMassOptions['length_unit']
    inertia_unit: string
    inertia_kg_length2: Record<string, number>
    component_masses_kg: number[]
    components: MassComponentEntry[]
    approximation: string
  }
  density_assumptions: Record<string, number>
  wetted_reference_ratio: number | null
  warnings: string[]
}

export type NativeParmSnapshot = Record<string, { name: string; value: number; relativePose?: (number | null)[] }>
export type NativeVspaeroMeta = {
  GeomSet: number; ThinGeomSet: number; RefFlag: number; WingID: string;
  UseModeFlag: 0 | 1; ModeID: string; CGUseModeFlag: 0 | 1; CGModeID: string;
  presets: Record<string, string>
}
export type IsolatedModelState =
  | { parameters: NativeParmSnapshot }
  | { vspaero: NativeVspaeroMeta }

export type IsolatedResult =
  | IsolatedModelState
  | IsolatedNativeAnalysis
  | IsolatedPythonResult
  | IsolatedDesignResult
  | IsolatedDesignInspection
  | IsolatedDesignPreview
  | IsolatedBlankBase
export interface SweepRequest {
  mode_id?: string
  caseLimit?: number
  name: string
  conditions?: IsolatedSweepConditions
  settings?: SweepSettings
  stability?: boolean
  stability_mode?: NativeAnalysisOptions['stability_mode']
  flight_grid?: NativeAnalysisOptions['flight_grid']
}

export type IsolatedJob =
  | { kind: 'native_analysis'; options: NativeAnalysisOptions }
  | { kind: 'python'; code: string; owner: string; solver?: boolean; max_solver_launches?: number }
  | { kind: 'design'; operations: DesignOperation[]; display?: boolean }
  | { kind: 'inspect'; query: DesignInspection }
  | { kind: 'preview' }
  | { kind: 'parm_snapshot' | 'vspaero_meta' }
  | { kind: 'blank' }
export type WorkerRequest = {
  bytes: Uint8Array<ArrayBuffer>
  name: string
  assets: string
} & IsolatedJob
export type NativeProgress = { stage: 'loading' | 'model' | 'solver' | 'solver_output' | 'completed'; detail?: string; solver_launches?: number }
export type WorkerResponse = { result: IsolatedResult } | (Omit<WorkerFailure, 'retire'> & { retire?: boolean }) | { progress: NativeProgress }
export type WorkerOptions = {
  signal?: AbortSignal
  timeoutMs?: number
  display?: boolean
  onProgress?: (progress: NativeProgress) => void
}
export type Snapshot = { bytes: Uint8Array; name: string }

export interface NativeAnalysisOptions {
  mode_id?: string
  analysis: 'vspaero_sweep' | 'vspaero_stability' | 'comp_mass' | 'parasite_drag' | 'wave_drag' | 'blade_element' | 'geometry_check' | 'surface_intersection' | 'fea_mesh' | 'export_cad' | 'planar_slice' | 'projection' | 'degen_geom' | 'surface_patches' | 'degen_geom_mesh'
  conditions?: IsolatedSweepConditions
  settings?: Record<string, number>
  mass?: CompMassOptions
  fea_structure_id?: string
  inputs?: Record<string, { type: 'int' | 'double' | 'string'; values: (string | number)[] }>
  export_format?: 'iges' | 'stl' | 'obj' | 'degen_geom' | 'svg' | 'dxf' | 'cart3d' | 'gmsh' | 'plot3d' | 'selig_airfoil' | 'iges_stitch' | 'bem'
  export_options?: Record<string, unknown>
  file_stem?: string
  prop_id?: string
  set?: number
  stability_mode?: '6dof' | 'pitch' | 'adjoint' | 'roll_rate' | 'pitch_rate' | 'yaw_rate'
  flight_grid?: { beta_deg?: number[]; mach?: number[]; reynolds?: number[]; control?: { group_index: number; deflection_deg: number[] } }
}
export interface IsolatedNativeAnalysis {
  solver_launches?: number
  snapshot_sha256: string
  analysis: NativeAnalysisOptions['analysis']
  native_analysis: string
  effective_inputs: Record<string, unknown>
  results: { root: string; objects: { id: string; name: string; fields: { name: string; type: number; index: number; value: unknown }[] }[] } | null
  products: { name: string; bytes: Uint8Array<ArrayBuffer>; sha256: string }[]
  warnings: string[]
  data?: unknown
}
