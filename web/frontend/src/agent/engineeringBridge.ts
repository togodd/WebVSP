import { effectGuard, EffectGuardError } from './effectGuard'
import { openWorkspaceModel } from '../workspace/openWorkspaceModel'
import { pythonEngineCall, workspaceEngineFs } from '../api/wasmEngine'
import { checkedWorkspacePath, workspacePath } from '../api/workspacePath'
import { useHistoryStore } from '../domain/history/historyStore'
import { createBrowserModelingService, type ModelIdentity } from '../modeling'
import type { EngineParameter } from '../modeling/parameterService'
import type { NativeJobMeasurement } from '../api/bridgeMeasurement'
import { useViewer } from '../viewer/store'
import { runWithApplyTransaction, useCandidateApply } from './candidateApply'
import { useCandidateView } from './candidateView'
import { cancelPendingCandidateLiveSync, useLiveSyncStore } from './liveSync'
import type { BrowserRunTarget } from './workspaceBridge'

export async function runEngineeringRead(api: string, target: BrowserRunTarget, args: Record<string, unknown>, measurement?: NativeJobMeasurement) {
  const service = createBrowserModelingService(measurement)
  try {
    if (api === 'engineering_model_inspect') {
      const info = await service.model.getInfo()
      const sets =
        args.include_sets === false
          ? []
          : typeof service.sets === 'function'
            ? await service.sets(info.identity)
            : []
      if (!args.include_links) return { ...info, sets }
      const names = async (method: string) => {
        const result = await pythonEngineCall('liveApi', method, 'V0\x1f0;')
        if (!Array.isArray(result) || !result.every(v => typeof v === 'string')) throw new Error(`Invalid ${method} result`)
        return result
      }
      const adv_link_names = await names('GetAdvLinkNames')
      const preset_groups = await names('GetVarPresetGroups')
      const modes = await names('GetAllModes')
      return { ...info, sets, adv_link_names, preset_groups, modes }
    }
    if (api === 'engineering_model_open') {
      // Replacing the live model discards unsaved edits, so the tool that reaches
      // this asks for explicit approval and the path must be an existing /work file.
      const check = effectGuard(target.project_id)
      const runId = target.run_id
      let path: string
      try {
        path = checkedWorkspacePath(await workspaceEngineFs(), workspacePath(String(args.path ?? '')),
          { allowRoot: false })
      } catch (error) {
        return { ok: false, code: 'OPEN_FAILED', effect_state: 'no_change',
          message: error instanceof Error ? error.message : 'Could not resolve the workspace path.' }
      }
      try {
        cancelPendingCandidateLiveSync()
        return await runWithApplyTransaction(async () => {
          await check('open_model', runId)
          await openWorkspaceModel(path)
          useCandidateApply.getState().clearUndo()
          useCandidateView.getState().clear()
          useViewer.getState().close()
          useLiveSyncStore.getState().clearSync()
          useHistoryStore.getState().clearCheckpoints()
          return await service.model.getInfo()
        })
      } catch (error) {
        if (error instanceof EffectGuardError) {
          return { ok: false, code: 'PERMISSION_DENIED', effect_state: 'no_change', message: error.message }
        }
        // OpenVSP may clear the old model before a read fails; a failed refresh
        // can also hide a successfully loaded model. Neither proves no change.
        return { ok: false, code: 'OUTCOME_UNKNOWN', effect_state: 'unknown',
          message: error instanceof Error ? error.message : 'Model open could not be confirmed.' }
      }
    }
    if (api !== 'engineering_geometry_inspect') throw new Error('Unknown engineering operation')
    const identity = args.identity as ModelIdentity
    const id = String(args.geometry_id ?? '')
    const section = typeof args.section_id === 'string' ? args.section_id : undefined
    const include = Array.isArray(args.include) ? args.include : []
    const { geometry, context } = await service.geometry.get(id, identity)
    const missing: string[] = []
    const sections = section || include.includes('sections') ? await service.parameter.listSurfaces(id, identity) : undefined
    if (section && !sections?.some(surface => surface.xsecs.includes(section))) {
      return { ok: false, code: 'CROSS_SECTION_NOT_FOUND', message: 'The section is not in this geometry.' }
    }
    let parameters: EngineParameter[] | undefined
    let ambiguous: string[] | undefined
    let parameter_id_sample: string[] | undefined
    if (include.includes('parameters') || include.includes('dimensions')) {
      const read = service.parameter
      const ids = section ? await read.listCrossSectionParameterIds(section, identity) : await read.listGeometryParameterIds(id, identity)
      const names = Array.isArray(args.parameter_names) ? args.parameter_names.map(name => String(name).toLowerCase()) : []
      const query = typeof args.parameter_query === 'string' ? args.parameter_query.trim().toLowerCase() : ''
      const wanted = new Set(names)
      const stationNames = new Set(['sweep', 'sweep_location', 'sec_sweep', 'sec_sweep_location',
        'span', 'root_chord', 'tip_chord', 'twist', 'dihedral'])
      const refs = Array.isArray(args.parameter_refs) ? new Set(args.parameter_refs) : undefined
      const selected = refs ? ids.filter(ref => refs.has(ref)) : ids
      const collected: EngineParameter[] = []
      parameters = collected
      // Station-level names repeat across a wing. Read each station's own bounded
      // catalogue first; this reaches Sweep on every panel without scanning the
      // whole geometry's hundreds of unrelated IDs.
      const stationWanted = !section && !refs && (query.length > 0 || [...wanted].some(name => stationNames.has(name)))
      if (stationWanted) {
        const isWing = geometry.type.toLowerCase() === 'wing'
        // XSec_0 on an OpenVSP Wing is the root airfoil station (holds real airfoil & root twist)
        // with no inboard panel; skip its unused panel-driver placeholders to avoid misleading values.
        const wingPanelOnlyNames = new Set([
          'span', 'projectedspan', 'area', 'root_chord', 'tip_chord', 'avg_chord',
          'taper', 'sweep', 'sweep_location', 'sec_sweep', 'sec_sweep_location', 'dihedral',
        ])
        const surfaces = await service.parameter.listSurfaces(id, identity)
        for (const surface of surfaces) {
          for (let stationIdx = 0; stationIdx < surface.xsecs.length; stationIdx += 1) {
            const station = surface.xsecs[stationIdx]
            const stationIds = await read.listCrossSectionParameterIds(station, identity)
            const values = await Promise.all(stationIds.map(parameterId =>
              read.getCrossSectionParameter(station, parameterId, identity)))
            for (const value of values) {
              const lowerName = value.name.toLowerCase()
              if (isWing && stationIdx === 0 && wingPanelOnlyNames.has(lowerName)) continue
              const haystack = `${value.name} ${value.group} ${value.container}`.toLowerCase()
              if (query ? haystack.includes(query) : wanted.has(lowerName)) collected.push(value)
            }
          }
        }
        if (collected.length) parameter_id_sample = collected.slice(0, 24).map(parameter => parameter.id)
      }
      const foundNames = new Set(collected.map(parameter => parameter.name.toLowerCase()))
      const stillMissing = wanted.size > 0 && [...wanted].some(name => !foundNames.has(name))
      if (!collected.length || stillMissing) {
      // Every value is a separate native read. A whole-geometry scan can exceed the
      // host call budget, so it is bounded; callers narrow it with parameter_names
      // or parameter_refs, or look at the returned id sample and ask again.
      const scanLimit = wanted.size ? Math.min(selected.length, wanted.size * 16 + 32) : 48
      const mayRepeat = !section && [...wanted].some(name => stationNames.has(name))
      let scanned = 0
      for (const parm of selected) {
        if (scanned >= scanLimit) { missing.push('parameter_scan_truncated'); break }
        scanned += 1
        const value = section ? await read.getCrossSectionParameter(section, parm, identity) : await read.getGeometryParameter(id, parm, identity)
        const haystack = `${value.name} ${value.group} ${value.container}`.toLowerCase()
        if (query ? haystack.includes(query) : !wanted.size || wanted.has(value.name.toLowerCase())) collected.push(value)
        const allFound = wanted.size > 0 && [...wanted].every(name =>
          collected.some(parameter => parameter.name.toLowerCase() === name))
        if (allFound && !mayRepeat) break
      }
      }
      if (collected.length > 48) missing.push('parameter_results_truncated')
      const counts = new Map<string, number>()
      for (const parameter of collected) {
        const key = parameter.name.toLowerCase()
        counts.set(key, (counts.get(key) ?? 0) + 1)
      }
      ambiguous = [...wanted].filter(name => (counts.get(name) ?? 0) > 1)
      // Cheap discovery for a follow-up call that requests specific names.
      parameter_id_sample = selected.slice(0, 24)
    }
    const dimensionNames = new Set(['TotalSpan', 'TotalArea', 'Span', 'Root_Chord', 'Tip_Chord', 'Length', 'Diameter'])
    const dimensions = include.includes('dimensions') ? parameters?.filter(p => p.value !== null && dimensionNames.has(p.name)).slice(0, 24).map(p => ({
      name: p.name, value: p.value, parameter_ref: p.id, section_id: section,
    })) : undefined
    if (include.includes('constraints')) missing.push('driver_constraints')
    return { identity, context, geometry, sections: include.includes('sections') ? sections : undefined,
      parameters: include.includes('parameters') ? parameters?.slice(0, 48) : undefined,
      parameter_id_sample,
      ...(ambiguous && ambiguous.length ? { ambiguous_parameter_names: ambiguous } : {}),
      dimensions, missing }
  } finally { service.close() }
}
