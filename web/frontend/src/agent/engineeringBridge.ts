import { openWorkspaceModel } from '../api/openWorkspaceModel'
import { workspaceEngineFs } from '../api/wasmEngine'
import { workspacePath } from '../api/workspacePersistence'
import { checkedWorkspacePath } from '../api/pythonSharedFs'
import { createBrowserModelingService, type ModelIdentity } from '../modeling'
import type { EngineParameter } from '../modeling/parameterService'

export async function runEngineeringRead(api: string, args: Record<string, unknown>) {
  const service = createBrowserModelingService()
  try {
    if (api === 'engineering_model_inspect') return await service.model.getInfo()
    if (api === 'engineering_model_open') {
      // Replacing the live model discards unsaved edits, so the tool that reaches
      // this asks for explicit approval and the path must be an existing /work file.
      const target = checkedWorkspacePath(await workspaceEngineFs(), workspacePath(String(args.path ?? '')),
        { allowRoot: false })
      await openWorkspaceModel(target)
      return await service.model.getInfo()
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
    let parameter_id_sample: string[] | undefined
    if (include.includes('parameters') || include.includes('dimensions')) {
      const read = service.parameter
      const ids = section ? await read.listCrossSectionParameterIds(section, identity) : await read.listGeometryParameterIds(id, identity)
      const names = Array.isArray(args.parameter_names) ? args.parameter_names.map(name => String(name).toLowerCase()) : []
      const refs = Array.isArray(args.parameter_refs) ? new Set(args.parameter_refs) : undefined
      const selected = refs ? ids.filter(ref => refs.has(ref)) : ids
      parameters = []
      // Every value is a separate native read. A whole-geometry scan can exceed the
      // host call budget, so it is bounded; callers narrow it with parameter_names
      // or parameter_refs, or look at the returned id sample and ask again.
      const wanted = new Set(names)
      const scanLimit = wanted.size ? Math.min(selected.length, wanted.size * 8 + 16) : 48
      let scanned = 0
      for (const parm of selected) {
        if (scanned >= scanLimit) { missing.push('parameter_scan_truncated'); break }
        scanned += 1
        const value = section ? await read.getCrossSectionParameter(section, parm, identity) : await read.getGeometryParameter(id, parm, identity)
        if (!wanted.size || wanted.has(value.name.toLowerCase())) parameters.push(value)
        if (wanted.size && parameters.length === wanted.size) break
      }
      if (parameters.length > 48) missing.push('parameter_results_truncated')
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
      parameter_id_sample, dimensions, missing }
  } finally { service.close() }
}
