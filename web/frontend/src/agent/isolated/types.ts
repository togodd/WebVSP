import type { GeometrySummary, PartSummary, VehicleSummary } from './inspectionSummary'
import type { WorkerFailure } from './workerErrors'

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

export type DesignStation = { surface_index: number; section_index: number }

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
  parent_id?: string
  sets?: string[]
  is_negative?: boolean
  has_mixed_polarity?: boolean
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
  serializedBaseSha256: string
  solver_launches: number
  stdout: string
  value: string
  profile?: import('../../python/pythonSession').ConsoleProfile
  geometries: DesignGeometry[]
  model_summary?: unknown
  summary_error?: string
  parameter_readback: {
    status: 'complete' | 'partial'
    adv_link_count: number | null
    rows: import('./advLinkReadback').ParameterChange[]
  }
}

export interface CompMassOptions {
  length_unit: 'm' | 'ft' | 'native'
  mass_mode?: 'stored' | 'effective_solid'
  stored_mass_unit?: 'kg' | 'lbm' | 'slug'
  /** Native squared length units; supplied explicitly, never guessed from tessellation. */
  reference_area?: number
  densities_kg_m3?: Record<string, number>
  slices?: number
  geom_set?: number
  mass_set?: number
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
    mass_set?: number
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

export interface StagedComponentFile {
  scope: 'project' | 'global'
  component_id: string
  size_bytes?: number
  sha256?: string
  content_base64: string
}

export type IsolatedJob =
  | { kind: 'native_analysis'; options: NativeAnalysisOptions }
  | { kind: 'python'; code: string; owner: string; solver?: boolean; max_solver_launches?: number; components?: StagedComponentFile[]; params?: Record<string, unknown> }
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
  onProgress?: (progress: NativeProgress) => void
}
export type Snapshot = { bytes: Uint8Array; name: string }

export interface NativeAnalysisOptions {
  mode_id?: string
  analysis: 'vspaero_sweep' | 'vspaero_stability' | 'comp_mass' | 'parasite_drag' | 'wave_drag' | 'eminton_lord' | 'blade_element' | 'geometry_check' | 'surface_intersection' | 'fea_mesh' | 'export_cad' | 'planar_slice' | 'projection' | 'degen_geom' | 'surface_patches' | 'degen_geom_mesh'
  conditions?: IsolatedSweepConditions
  settings?: Record<string, number>
  mass?: CompMassOptions
  fea_structure_id?: string
  fea_export_formats?: Array<'calculix' | 'nastran' | 'gmsh' | 'stl' | 'mass' | 'step' | 'iges'>
  inputs?: Record<string, { type: 'int' | 'double' | 'string'; values: (string | number)[] } | { type: 'vec3d'; values: [number, number, number][] }>
  export_format?: 'iges' | 'stl' | 'obj' | 'degen_geom' | 'svg' | 'dxf' | 'cart3d' | 'gmsh' | 'plot3d' | 'selig_airfoil' | 'iges_stitch' | 'step' | 'step_stitch' | 'bem'
  export_options?: Record<string, unknown>
  file_stem?: string
  prop_id?: string
  set?: number
  cp_slices?: { x?: number[]; y?: number[]; z?: number[] }
  trim?: { cl_required: number; tolerance?: number; max_iterations?: number }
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
