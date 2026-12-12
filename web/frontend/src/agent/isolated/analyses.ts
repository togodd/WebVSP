import { sha256Hex } from '../../lib/crypto'
import type { IsolatedEngine } from './engine'
import type { IsolatedNativeAnalysis, NativeAnalysisOptions } from './types'
import { BASE, packet, finite } from './utils'
import { runSweep } from './solver'
import { computeCompMass } from './compMass'
import { createModelQueries } from './model'
import { nativeInputOverrides, verifyNativeInputs, verifyParasiteFlow } from './nativeInputs'
import { geometryFailure } from './workerErrors'

const analyses = { parasite_drag: 'ParasiteDrag', wave_drag: 'WaveDrag', eminton_lord: 'EmintonLord', blade_element: 'BladeElement',
  geometry_check: 'GeometryAnalysis', surface_intersection: 'SurfaceIntersection', fea_mesh: 'FeaMeshAnalysis', export_cad: 'DegenGeom', planar_slice: 'PlanarSlice', projection: 'Projection', degen_geom: 'DegenGeom', surface_patches: 'SurfacePatches', degen_geom_mesh: 'DegenGeomMesh' } as const

export async function runNativeAnalysis(engine: IsolatedEngine, digest: string, options: NativeAnalysisOptions, caseLimit = 41): Promise<IsolatedNativeAnalysis> {
  const { call, fs } = engine
  if (options.cp_slices) throw new Error('Inline cp_slices (CpSlicer via vsploads) requires the Native Sidecar executor.')
  if (options.trim) throw new Error('Native VSPAERO -trim requires the Native Sidecar executor.')
  if (options.fea_export_formats?.length) throw new Error('Same-process FeaMeshExport requires the Native Sidecar executor.')
  if (options.analysis === 'vspaero_stability' && [options.flight_grid?.beta_deg, options.flight_grid?.mach, options.flight_grid?.reynolds].some(axis => (axis?.length ?? 1) > 1)) throw new Error('Stability requires scalar Beta/Mach/Reynolds; use vspaero_sweep for Cartesian flow grids')
  if (options.flight_grid?.control) {
    if (!['vspaero_sweep', 'vspaero_stability'].includes(options.analysis)) throw new Error('Flight grids require VSPAERO')
    const grid = options.flight_grid
    const deltas = grid.control?.deflection_deg ?? [undefined]
    if (!deltas.length || (grid.beta_deg?.length ?? 1) * (grid.mach?.length ?? 1) * (grid.reynolds?.length ?? 1) * deltas.length * (options.conditions?.alpha_points ?? 1) > 41 ||
        deltas.some(value => value !== undefined && (!finite(value) || Math.abs(value) > 90))) throw new Error('Invalid or oversized alpha/beta/Mach/control grid (41 cases maximum)')
    const bytes = new Uint8Array(fs.readFile(`${BASE}.vsp3`))
    const runs: unknown[] = [], products: IsolatedNativeAnalysis['products'] = []
    let size = 0, solverLaunches = 0
    for (const delta of deltas) {
      await engine.reset()
      fs.chdir('/work')
      fs.writeFile(`${BASE}.vsp3`, bytes)
      const opened = await call<{ ok: boolean }>('readFile', `${BASE}.vsp3`)
      if (!opened.ok) throw new Error('Cannot reopen flight-grid source')
      if (grid.control) {
        const model = createModelQueries(call)
        const groups = await model.api<string[]>('GetControlSurfaceGroupIDVec', 'V0')
        const id = groups[grid.control.group_index]
        if (!id || !Number.isInteger(grid.control.group_index) || delta === undefined) throw new Error('Unknown control surface group index')
        const parms = await model.containerParms(id)
        const angle = parms.filter(parm => parm.name === 'DeflectionAngle')
        const active = parms.find(parm => parm.name === 'ActiveFlag')
        if (angle.length !== 1 || active?.value !== 1) throw new Error('Control group must have one angle and be active')
        const actual = await call<number>('liveParmSetUpdate', angle[0].id, '', delta)
        if (actual !== delta) throw new Error('Control deflection did not read back')
      }
      const single = { ...options, flight_grid: { ...grid, control: undefined } }
      const result = await runNativeAnalysis(engine, digest, single, Math.floor(caseLimit / deltas.length))
      solverLaunches += result.solver_launches ?? 0
      runs.push({ control: grid.control ? { group_index: grid.control.group_index, deflection_deg: delta } : null,
        data: result.data, effective_inputs: result.effective_inputs, warnings: result.warnings })
      for (const product of result.products) {
        size += product.bytes.byteLength
        if (size > 32 * 1024 * 1024) throw new Error('Flight-grid products exceed 32 MiB')
        products.push({ ...product, name: `c${runs.length}-${product.name}` })
      }
    }
    return { solver_launches: solverLaunches, snapshot_sha256: digest, analysis: options.analysis, native_analysis: 'VSPAEROSweep', effective_inputs: { flight_grid: grid },
      results: null, data: { runs }, products, warnings: ['Each control setting reopens the frozen model; Alpha/Beta/Mach/Reynolds use one native multidimensional sweep.'] }
  }
  const warnings = ['Raw native results in the configured model and analysis units. This receipt does not certify mesh quality, convergence, aircraft performance or structural strength.']
  if (options.analysis === 'vspaero_sweep' || options.analysis === 'vspaero_stability') {
    const result = await runSweep(engine, createModelQueries(call), { name: '', caseLimit, mode_id: options.mode_id,
      conditions: options.conditions, settings: options.settings, stability: options.analysis === 'vspaero_stability', stability_mode: options.stability_mode, flight_grid: options.flight_grid }, digest)
    const { products = [], ...data } = result
    const bodyWarning = result.geometry_diagnostic?.thin_body_warning
    if (bodyWarning) warnings.push('ThinGeomSet contains a fuselage or pod. Check geometry_diagnostic and use a disjoint thick set if needed.')
    return { solver_launches: engine.solverLaunches, analysis: options.analysis, native_analysis: 'VSPAEROSweep', snapshot_sha256: digest,
      effective_inputs: 'sweepInputs' in result ? { geometry: result.geometryInputs, sweep: result.sweepInputs } : { geometry: result.geometry_inputs, sweep: result.sweep_inputs },
      results: null, data, products, warnings }
  }
  if (options.settings && Object.keys(options.settings).length && options.analysis !== 'parasite_drag') {
    throw new Error(`${options.analysis} does not accept options.settings; use typed options.inputs`)
  }
  if (options.analysis === 'comp_mass') {
    if (!options.mass || !['m','ft','native'].includes(options.mass.length_unit)) throw new Error('Explicit mass/length options are required')
    const data = await computeCompMass(engine, createModelQueries(call), digest, options.mass, options.mode_id)
    return { analysis: options.analysis, native_analysis: 'CompGeom+MassProp', snapshot_sha256: digest, effective_inputs: { ...options.mass, mode_id: options.mode_id ?? null }, results: null, data, products: [], warnings }
  }
  const analysis = analyses[options.analysis]
  if (!analysis || options.inputs && Object.keys(options.inputs).length > 64) throw new Error('Invalid native analysis options')
  const inventory = await call<string[]>('liveListAnalysis')
  if (!inventory.includes(analysis)) throw new Error(`This native build does not register ${analysis}`)
  if (options.analysis === 'fea_mesh') {
    if (!options.fea_structure_id) throw new Error('FEA meshing requires an explicit native structure ID from the frozen snapshot')
    const api = createModelQueries(call).api
    await api('SetFeaMeshStructID', 's', options.fea_structure_id)
    if (await api<string>('GetFeaMeshStructID', 'S0') !== options.fea_structure_id) throw new Error('FEA structure binding failed')
  }
  await call('setVspFileName', `${BASE}.vsp3`)
  let results: IsolatedNativeAnalysis['results'] = null
  const inputs: Record<string, unknown> = {}
  const before = new Set(fs.readdir('/work'))
  if (options.analysis === 'export_cad' && options.export_format !== 'degen_geom') {
    const format = options.export_format ?? 'stl'
    if (format === 'step' || format === 'step_stitch') {
      throw new Error('STEP AP203 export requires the Native Sidecar executor (WASM builds omit STEPCode); switch to iges/stl or enable native worker.')
    }
    const type = { iges: 14, stl: 2, obj: 20, svg: 18, dxf: 16, cart3d: 6, gmsh: 10, plot3d: 13, selig_airfoil: 21, iges_stitch: 26, bem: 15 }[format]
    if (type === undefined || !Number.isInteger(options.set ?? 0) || (options.set ?? 0) < 0) throw new Error('Invalid export format or set')
    if (format === 'bem') {
      if (!options.prop_id) throw new Error('BEM export requires an explicit native propeller geometry ID in prop_id')
      const api = createModelQueries(call).api
      await api('SetBEMPropID', 's', options.prop_id)
      if (await api<string>('GetBEMPropID', 'S0') !== options.prop_id) throw new Error('Native BEM propeller binding did not read back')
      inputs.PropID = options.prop_id
    }
    const exportOpts = options.export_options
    const appliedOpts: Record<string, unknown> = {}
    if (exportOpts && typeof exportOpts === 'object') {
      const api = createModelQueries(call).api
      const setParm = async (container: string, group: string, name: string, val: number): Promise<boolean> => {
        if (!container) return false
        const pid = await call<string>('liveParmFind', container, `${group}\x1f${name}`)
        if (!pid) return false
        await call('liveParmSetById', pid, '', val)
        return true
      }
      const lenUnits: Record<string, number> = { mm: 0, cm: 1, m: 2, in: 3, ft: 4, yd: 5 }
      const delims: Record<string, number> = { comma: 0, underscore: 1, space: 2, none: 3 }
      if (exportOpts.len_unit !== undefined) {
        if (typeof exportOpts.len_unit !== 'string' || !(exportOpts.len_unit in lenUnits)) {
          throw new Error(`Invalid export len_unit: ${String(exportOpts.len_unit)}`)
        }
      }
      if (exportOpts.label_delim !== undefined) {
        if (typeof exportOpts.label_delim !== 'string' || !(exportOpts.label_delim in delims)) {
          throw new Error(`Invalid export label_delim: ${String(exportOpts.label_delim)}`)
        }
      }
      if (exportOpts.to_cubic_tol !== undefined) {
        if (typeof exportOpts.to_cubic_tol !== 'number' || !finite(exportOpts.to_cubic_tol) || exportOpts.to_cubic_tol <= 0) {
          throw new Error('export_options.to_cubic_tol must be a positive finite number')
        }
      }
      if (format === 'iges') {
        const veh = await api<string>('FindContainer', 'Si', 'Vehicle', 0)
        if (typeof exportOpts.len_unit === 'string' && await setParm(veh, 'IGESSettings', 'LenUnit', lenUnits[exportOpts.len_unit])) {
          appliedOpts.len_unit = exportOpts.len_unit
        }
        if (typeof exportOpts.to_cubic_tol === 'number' && await setParm(veh, 'IGESSettings', 'ToCubicTol', exportOpts.to_cubic_tol)) {
          appliedOpts.to_cubic_tol = exportOpts.to_cubic_tol
        }
        if (typeof exportOpts.label_delim === 'string' && await setParm(veh, 'IGESSettings', 'LabelDelim', delims[exportOpts.label_delim])) {
          appliedOpts.label_delim = exportOpts.label_delim
        }
        for (const [k, p] of [
          ['split_surfs', 'SplitSurfs'], ['split_subsurfs', 'SplitSubSurfs'],
          ['to_cubic', 'ToCubic'], ['trim_te', 'TrimTE'], ['merge_le_te', 'MergeLETE'],
          ['export_prop_main_surf', 'ExportPropMainSurf'],
          ['label_id', 'LabelID'], ['label_name', 'LabelName'], ['label_surf_no', 'LabelSurfNo'],
          ['label_split_no', 'LabelSplitNo'], ['label_airfoil_part', 'LabelAirfoilPart'],
        ] as const) {
          if (typeof exportOpts[k] === 'boolean' && await setParm(veh, 'IGESSettings', p, exportOpts[k] ? 1 : 0)) {
            appliedOpts[k] = exportOpts[k]
          }
        }
      } else if (format === 'iges_stitch') {
        const isect = await api<string>('FindContainer', 'Si', 'IntersectSettings', 0)
        if (typeof exportOpts.len_unit === 'string' && await setParm(isect, 'ExportIntersect', 'CADLenUnit', lenUnits[exportOpts.len_unit])) {
          appliedOpts.len_unit = exportOpts.len_unit
        }
        if (typeof exportOpts.to_cubic === 'boolean' && await setParm(isect, 'ExportIntersect', 'DemoteSurfsCubicFlag', exportOpts.to_cubic ? 1 : 0)) {
          appliedOpts.to_cubic = exportOpts.to_cubic
        }
        if (typeof exportOpts.to_cubic_tol === 'number' && await setParm(isect, 'ExportIntersect', 'CubicSurfTolerance', exportOpts.to_cubic_tol)) {
          appliedOpts.to_cubic_tol = exportOpts.to_cubic_tol
        }
        if (typeof exportOpts.label_delim === 'string' && await setParm(isect, 'ExportIntersect', 'CADLabelDelim', delims[exportOpts.label_delim])) {
          appliedOpts.label_delim = exportOpts.label_delim
        }
        for (const [k, p] of [
          ['label_id', 'CADLabelID'], ['label_name', 'CADLabelName'],
          ['label_surf_no', 'CADLabelSurfNo'], ['label_split_no', 'CADLabelSplitNo'],
        ] as const) {
          if (typeof exportOpts[k] === 'boolean' && await setParm(isect, 'ExportIntersect', p, exportOpts[k] ? 1 : 0)) {
            appliedOpts[k] = exportOpts[k]
          }
        }
      } else if (format === 'stl') {
        const veh = await api<string>('FindContainer', 'Si', 'Vehicle', 0)
        if (typeof exportOpts.multi_solid === 'boolean' && await setParm(veh, 'STLSettings', 'MultiSolid', exportOpts.multi_solid ? 1 : 0)) {
          appliedOpts.multi_solid = exportOpts.multi_solid
        }
        if (typeof exportOpts.export_prop_main_surf === 'boolean' && await setParm(veh, 'STLSettings', 'ExportPropMainSurf', exportOpts.export_prop_main_surf ? 1 : 0)) {
          appliedOpts.export_prop_main_surf = exportOpts.export_prop_main_surf
        }
      }
      await call('liveUpdate')
    }
    const ext = ({ iges: 'igs', iges_stitch: 'igs', cart3d: 'tri', gmsh: 'msh', plot3d: 'p3d', selig_airfoil: 'dat' } as Record<string, string>)[format] ?? format
    const stem = (options.file_stem || 'model').replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^[._-]+|[._-]+$/g, '') || 'model'
    await call('exportFile', `/work/${stem}.${ext}`, String(type), options.set ?? 0)
    inputs.Set = options.set ?? 0
    inputs.Format = format
    if (Object.keys(appliedOpts).length) inputs.ExportOptions = appliedOpts
  } else {
    await call('liveAnalysisDefaults', analysis)
    const names = await call<string[]>('liveAnalysisInputNames', analysis)
    const requestedParasiteMach =
      options.analysis === 'parasite_drag'
        ? (options.settings?.Mach ?? (options.inputs?.Mach?.values?.[0] as number | undefined))
        : undefined
    const override = await nativeInputOverrides(options, names, name => call<number>('liveAnalysisInputType', analysis, name))
    let waveSrefOverride: number | null = null
    if (options.analysis === 'wave_drag') {
      const srefBinding = override.Sref
      const refFlagBinding = override.RefFlag
      delete override.Sref
      delete override.RefFlag
      if (srefBinding) {
        if (srefBinding.values.length !== 1) {
          throw new Error('WaveDrag Sref must be a single positive finite number')
        }
        const val = srefBinding.values[0]
        if (typeof val !== 'number' || !finite(val) || val < 0.001 || val > 1e12) {
          throw new Error(`WaveDrag Sref out of native bounds [0.001, 1e12]: ${String(val)}`)
        }
        if (refFlagBinding && (refFlagBinding.values.length !== 1 || refFlagBinding.values[0] !== 0)) {
          throw new Error('Explicit WaveDrag Sref requires RefFlag=0 (MANUAL_REF)')
        }
        const api = createModelQueries(call).api
        const settings = await api<string>('FindContainer', 'Si', 'WaveDragSettings', 0)
        if (!settings) throw new Error('WaveDragSettings container not found in native OpenVSP model')
        const rfPid = await call<string>('liveParmFind', settings, 'WaveDrag\x1fRefFlag')
        if (rfPid) {
          await call('liveParmSetById', rfPid, '', 0)
          await call('liveUpdate')
        }
        const srefPid = await call<string>('liveParmFind', settings, 'WaveDrag\x1fSref')
        if (!srefPid) throw new Error('WaveDragSettings.WaveDrag.Sref parameter not found')
        await call('liveParmSetById', srefPid, '', val)
        await call('liveUpdate')
        const obs = await call<number>('liveParmGet', settings, 'WaveDrag\x1fSref')
        if (!finite(obs) || Math.abs(obs - val) > 1e-6 * Math.max(1, Math.abs(val))) {
          throw new Error(`WaveDrag Sref readback mismatch: requested ${val}, got ${obs}`)
        }
        waveSrefOverride = val
      } else if (refFlagBinding) {
        const rfVal = refFlagBinding.values[0]
        if (refFlagBinding.values.length !== 1 || (rfVal !== 0 && rfVal !== 1)) {
          throw new Error('WaveDrag RefFlag must be a single integer 0 or 1')
        }
        const api = createModelQueries(call).api
        const settings = await api<string>('FindContainer', 'Si', 'WaveDragSettings', 0)
        const rfPid = settings ? await call<string>('liveParmFind', settings, 'WaveDrag\x1fRefFlag') : ''
        if (rfPid) {
          await call('liveParmSetById', rfPid, '', rfVal)
          await call('liveUpdate')
        }
      }
    }
    if (options.mode_id) {
      if (options.analysis === 'projection') {
        if ('TargetModeID' in override || 'TargetType' in override)
          throw new Error('Provide native Mode through mode_id or typed inputs')
        override.TargetType = { type: 'int', values: [2] }
        override.TargetModeID = { type: 'string', values: [options.mode_id] }
      } else {
        if ('ModeID' in override || 'UseModeFlag' in override)
          throw new Error('Provide native Mode through mode_id or typed inputs')
        override.ModeID = { type: 'string', values: [options.mode_id] }
        override.UseModeFlag = { type: 'int', values: [1] }
      }
    }
    if (options.analysis === 'blade_element') {
      if (override.PropID?.type !== 'string' || override.PropID.values.length !== 1 ||
          typeof override.PropID.values[0] !== 'string' || !override.PropID.values[0]) {
        throw new Error('BladeElement requires PropID as one native geometry ID string')
      }
      override.ExportBEMFlag = { type: 'int', values: [1] }
      override.BEMFileName ??= { type: 'string', values: ['/work/blade_element.bem'] }
    }
    if (options.analysis === 'export_cad') {
      const exportOpts = options.export_options ?? {}
      const writeCsv = exportOpts.write_csv === false ? 0 : 1
      const writeM = exportOpts.write_m === true ? 1 : 0
      override.WriteCSVFlag = { type: 'int', values: [writeCsv || (!writeM ? 1 : 0)] }
      override.WriteMFileFlag = { type: 'int', values: [writeM] }
      if (options.set !== undefined) override.Set = { type: 'int', values: [options.set] }
    }
    if (options.analysis === 'eminton_lord') {
      const xVals = override.X_vec?.values
      const aVals = override.Area_vec?.values
      if (!Array.isArray(xVals) || !Array.isArray(aVals) || xVals.length < 3 || xVals.length !== aVals.length) {
        throw new Error('EmintonLord requires X_vec and Area_vec double arrays of equal length >= 3.')
      }
      for (let i = 0; i < xVals.length - 1; i++) {
        if (typeof xVals[i] !== 'number' || typeof xVals[i + 1] !== 'number' || (xVals[i + 1] as number) <= (xVals[i] as number)) {
          throw new Error('EmintonLord X_vec must be strictly increasing finite numbers.')
        }
      }
    }
    for (const [name, binding] of Object.entries(override)) {
      if (binding.type === 'vec3d') throw new Error(`VEC3D native input ${name} requires the Native Sidecar executor.`)
      if (!names.includes(name) || !['int','double','string'].includes(binding.type) || !Array.isArray(binding.values) || binding.values.length < 1 || binding.values.length > 1024) throw new Error(`Unknown or invalid native input ${name}`)
      const type = { int: 1, double: 2, string: 3 }[binding.type]
      if (await call<number>('liveAnalysisInputType', analysis, name) !== type) throw new Error(`Native type mismatch for ${name}`)
      for (const value of binding.values) {
        if (binding.type === 'string' ? typeof value !== 'string' || value.length > 256 || value.includes('\0') : !finite(value) || binding.type === 'int' && !Number.isSafeInteger(value)) throw new Error(`Invalid native value for ${name}`)
        if (binding.type === 'string' && /(?:FileName|File|Path)$/i.test(name) && value !== '' && !(typeof value === 'string' && /^\/work\/[\w.-]+$/.test(value))) throw new Error('Analysis output paths must be files in the isolated workspace')
      }
      const suffix = { int: 'Int', double: 'Double', string: 'String' }[binding.type]
      await call(`liveAnalysisSet${suffix}`, analysis, packet(name, ...binding.values))
    }
    if (options.analysis === 'parasite_drag') {
      const [useMode] = await call<number[]>('liveAnalysisGetInt', analysis, 'UseModeFlag')
      const model = createModelQueries(call)
      let [set] = await call<number[]>('liveAnalysisGetInt', analysis, 'GeomSet')
      if (useMode) {
        const [mode] = await call<string[]>('liveAnalysisGetString', analysis, 'ModeID')
        if (!(await model.api<string[]>('GetAllModes', 'V0')).includes(mode)) {
          throw geometryFailure('INVALID_GEOM_MODE', 'preflight', 'Parasite drag Mode does not exist on this snapshot.',
            'Use a valid Mode from this snapshot or disable Mode selection.', { mode_id: mode })
        }
        const parm = await call<string>('liveParmFind', mode, 'Sets\x1fNormalSet')
        set = Number((await model.getParm(parm)).value)
      }
      const count = await call<number>('liveNumSets')
      const valid = Number.isInteger(set) && set >= 0 && set < count
      if (!valid || !(await call<string[]>('liveGeomSetAtIndex', '', '', set)).length) {
        throw geometryFailure(valid ? 'EMPTY_GEOM_SET' : 'INVALID_GEOM_SET', 'preflight',
          `Parasite drag geometry set ${set} ${valid ? 'has no members' : 'does not exist'} on this snapshot.`,
          'Confirm a nonempty outer-mold-line set. Keep any independent successful receipts; retry only the affected analysis.',
          { GeomSet: set, set_count: count, use_mode: Boolean(useMode) })
      }
    }
    const root = await call<string>('liveAnalysisRun', analysis)
    if (!root) throw new Error('Native analysis returned no result')
    // Record every effective native input after native execution policy applied;
    // do not label only the overrides as
    // the complete analysis configuration.
    for (const name of names) {
      const type = await call<number>('liveAnalysisInputType', analysis, name)
      const suffix = { 1: 'Int', 2: 'Double', 3: 'String' }[type]
      if (suffix) inputs[name] = await call(`liveAnalysisGet${suffix}`, analysis, name)
    }
    verifyNativeInputs(override, inputs)
    if (options.analysis === 'wave_drag') {
      const api = createModelQueries(call).api
      const settings = await api<string>('FindContainer', 'Si', 'WaveDragSettings', 0)
      const obs = await call<number>('liveParmGet', settings, 'WaveDrag\x1fSref')
      inputs.NativeReferenceArea = [obs]
      if (waveSrefOverride !== null) {
        inputs.SrefOverridden = [1]
        if (!finite(obs) || Math.abs(obs - waveSrefOverride) > 1e-6 * Math.max(1, Math.abs(waveSrefOverride))) {
          throw new Error(`WaveDrag Sref post-run mismatch: requested ${waveSrefOverride}, OpenVSP used ${obs}`)
        }
      }
    }
    results = await call<NonNullable<IsolatedNativeAnalysis['results']>>('liveResultTree', root)
    if (results.root !== root || !results.objects.length || results.objects.every(item => !item.fields.length)) throw new Error('Native analysis returned no inspectable fields')
    if (options.analysis === 'parasite_drag') {
      const rootResult = results.objects.find(item => item.id === root)
      if (!rootResult) throw new Error('Missing ParasiteDrag root result')
      verifyParasiteFlow(override, rootResult.fields, typeof requestedParasiteMach === 'number' ? requestedParasiteMach : undefined)
    }
    if (options.analysis === 'geometry_check' && results.objects.some(item => item.fields.some(field => field.name === 'ResultsVec' && Array.isArray(field.value) && !field.value.length))) {
      throw new Error('GeometryAnalysis has no configured interference cases; no geometry checks were performed. Configure native check cases before retrying.')
    }
  }
  const products: IsolatedNativeAnalysis['products'] = []
  let size = 0
  for (const name of fs.readdir('/work')) {
    if (before.has(name) || !fs.isFile(fs.stat(`/work/${name}`).mode)) continue
    const bytes = new Uint8Array(fs.readFile(`/work/${name}`))
    if (!bytes.byteLength) continue
    size += bytes.byteLength
    if (size > 32 * 1024 * 1024) throw new Error('Native products exceed the 32 MiB transport bound')
    products.push({ name, bytes, sha256: await sha256Hex(bytes) })
  }
  if (options.analysis === 'export_cad' && !products.length) throw new Error('Native export did not produce a nonempty file')
  return { snapshot_sha256: digest, analysis: options.analysis, native_analysis: analysis, effective_inputs: inputs,
    results, products, warnings }
}
