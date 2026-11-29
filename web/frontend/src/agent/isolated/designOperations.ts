import { applyParameterOperation } from './parameterOperation'
import type { Model, ModelQueries } from './model'
import type { DesignOperation, DesignSurface } from './types'
import type { DesignBuildState } from './designState'
import type { DesignResolution } from './designResolution'
import type { DesignParameters } from './designParameters'
import { isNativeOperation, applyNativeOperation } from './nativeOperations'
import { applyAirfoilProfile } from './airfoilOperation'
import type { VspModule } from './engineTypes'
export async function applyDesignOperations(
  operations: DesignOperation[],
  model: ModelQueries,
  state: DesignBuildState,
  resolution: DesignResolution,
  parameters: DesignParameters,
  fs: VspModule['FS'],
) {
  const { call } = model
  const { refs, ids, types, airfoilChecks, readback, geometryNames } = state
  const { targetId, sectionId } = resolution
  const { setParameter } = parameters
  const resolutionErrors: string[] = []
  for (const [operationIndex, op] of operations.entries()) {
    try {
      if (op.kind === 'set_airfoil_profile') {
        await applyAirfoilProfile(op, model, state, resolution, parameters, fs)
      } else if (isNativeOperation(op)) {
        await applyNativeOperation(op, model, state, resolution)
      } else if (op.kind === 'set_container_parameter') {
        if ((op.container_id === undefined) === (op.container_name === undefined) || !Number.isFinite(op.value))
          throw new Error('A finite value and exactly one container selector are required')
        const id = op.container_id ?? await model.containerId(op.container_name!)
        const rows = await model.containerParms(id)
        const matches = rows.filter(p => 'parameter_ref' in op.parameter
          ? p.id === op.parameter.parameter_ref
          : p.name === op.parameter.name && (!op.parameter.group || p.groupName === op.parameter.group || p.group === op.parameter.group))
        if (matches.length !== 1) throw new Error(`Container parameter matched ${matches.length} native parameters`)
        const before = matches[0]
        if (before.value === null || !before.active || (before.lower !== null && op.value < before.lower) || (before.upper !== null && op.value > before.upper))
          throw new Error('Container parameter is inactive or outside native limits')
        await call('liveParmSetUpdate', before.id, '', op.value)
        const after = await model.getParm(before.id)
        if (after.container !== id || after.value === null || Math.abs(after.value - op.value) > 1e-9 * Math.max(1, Math.abs(op.value)))
          throw new Error('Native container parameter readback mismatch')
        state.checks.push({ id: before.id, name: before.name, value: op.value })
        readback.push({ kind: op.kind, container_id: id, container_name: await model.api<string>('GetContainerName', 'S', id),
          parameters: [{ parameter_ref: before.id, name: before.name, previous: before.value, actual: after.value,
            requested: op.value, ...{ container: id, groupName: before.groupName, group: before.group } }] })
      } else if (op.kind === 'add_geometry') {
        // Whatever this engine build can create is allowed; the listed types are the
        // authority, not a hardcoded subset (Cone, BodyOfRevolution, Stack… vary).
        const type = types.find((name) => name.toLowerCase() === op.type.toLowerCase())
        if (!type) {
          throw new Error(`Unsupported geometry type ${op.type}. Available: ${types.join(', ')}`)
        }
        if (refs.has(op.ref)) throw new Error('Duplicate geometry reference')
        const parent = op.parent ? targetId(op.parent) : ''
        const { id } = await call<{ id: string }>('addGeom', type, parent)
        if (!id || ids.has(id)) throw new Error('OpenVSP could not create a unique geometry')
        if (op.name) await call('liveSetGeomName', id, op.name)
        refs.set(op.ref, id)
        ids.add(id)
        const geometry = (await call<Model>('model')).geoms.find((g) => g.id === id)
        // The engine created this id from its own type list, so an exact type-string
        // match is not a meaningful check (aliases differ); verify identity, parentage
        // and the name we set.
        if (
          !geometry ||
          geometry.id !== id ||
          (parent !== '' && (geometry.parent ?? '') !== parent) ||
          (op.name && geometry.name !== op.name)
        ) {
          throw new Error(
            `Native creation readback did not match the requested geometry (${type} → ${geometry ? `${geometry.type}/${geometry.name}` : 'missing'})`,
          )
        }
        geometryNames.set(id, geometry.name)
        readback.push({
          kind: op.kind,
          geometry_id: id,
          ref: op.ref,
          name: geometry.name,
          type: geometry.type,
        })
      } else if (
        op.kind === 'vspaero_auto_group' ||
        op.kind === 'vspaero_group_name' ||
        op.kind === 'vspaero_add_all' ||
        op.kind === 'vspaero_ref_wing'
      ) {
        if (op.kind === 'vspaero_auto_group') {
          await call('liveVSPAEROAutoGroup')
        } else if (op.kind === 'vspaero_group_name') {
          if (!Number.isInteger(op.index) || op.index < 0 || op.index > 99)
            throw new Error('Group index must be 0…99')
          // Group 0 does not exist until control surfaces are grouped; VSPAERO rejects
          // naming or filling a group that is not there yet.
          const existing = await call<unknown>('liveVSPAEROGetCSName', '', '', op.index)
          if (typeof existing !== 'string' || !existing) await call('liveVSPAEROAutoGroup')
          await call('liveVSPAEROSetCSName', op.name, '', op.index)
          const stored = await call<unknown>('liveVSPAEROGetCSName', '', '', op.index)
          if (typeof stored === 'string' && stored && stored !== op.name) {
            throw new Error(`OpenVSP kept the group name as ${stored}`)
          }
        } else if (op.kind === 'vspaero_add_all') {
          const existing = await call<unknown>('liveVSPAEROGetCSName', '', '', op.index)
          if (typeof existing !== 'string' || !existing) await call('liveVSPAEROAutoGroup')
          await call('liveVSPAEROAddAllCSGroup', '', '', op.index)
        } else {
          await call('liveVSPAEROSetRefWing', targetId(op.target))
          const ref = await call<unknown>('liveVSPAERORefWing')
          if (typeof ref === 'string' && ref !== targetId(op.target)) {
            throw new Error('OpenVSP did not adopt the reference wing')
          }
        }
        // Group operations belong to no geometry: omit the id instead of sending ''.
        readback.push({
          kind: op.kind,
          ...(op.kind === 'vspaero_ref_wing' ? { geometry_id: targetId(op.target) } : {}),
          parameters: [],
        })
      } else {
        const id = targetId(op.target)
        if (op.kind === 'set_parameter') {
          await applyParameterOperation(op, id, model, state, resolution, parameters)
          continue
        }
        const station =
          'section' in op && op.section && 'section_index' in op.section ? op.section : undefined
        const section = station ? await sectionId(id, station) : undefined
        if (op.kind === 'rename_geometry') {
          await call('liveSetGeomName', id, op.name)
          const renamed = (await call<Model>('model')).geoms.find((g) => g.id === id)
          if (!renamed || renamed.name !== op.name)
            throw new Error('OpenVSP did not rename the geometry')
          geometryNames.set(id, renamed.name)
          readback.push({
            kind: op.kind,
            geometry_id: id,
            name: op.name,
            parameters: [],
          })
        } else if (op.kind === 'reparent_geometry') {
          const parent = op.parent ? targetId(op.parent) : ''
          await call('liveSetGeomParent', id, parent)
          await call('liveUpdate')
          const moved = (await call<Model>('model')).geoms.find((g) => g.id === id)
          if (!moved || (moved.parent ?? '') !== parent)
            throw new Error('OpenVSP did not reparent the geometry')
          readback.push({ kind: op.kind, geometry_id: id, parameters: [] })
        } else if (op.kind === 'delete_geometry') {
          await call('liveDeleteGeom', id, '', 0)
          await call('liveUpdate')
          if ((await call<Model>('model')).geoms.some((g) => g.id === id))
            throw new Error('OpenVSP did not delete the geometry')
          ids.delete(id)
          geometryNames.delete(id)
          readback.push({ kind: op.kind, geometry_id: id, parameters: [] })
        } else if (op.kind === 'add_section') {
          const surfaces = await call<DesignSurface[]>('geomXSecs', id)
          const surfaceIndex = op.section?.surface_index ?? 0
          const surface = surfaces[surfaceIndex]
          if (!surface || !surface.xsecs.length)
            throw new Error(`Geometry has no sections on surface ${surfaceIndex}`)
          // Anchor on a real section id: numeric indices shift as sections are cut and
          // inserted, which is how "InsertXSec ... Out of Range" used to happen.
          const shape = op.shape ?? 7 // four-series airfoil
          let created = ''
          for (let attempt = 0; attempt < 2; attempt += 1) {
            const at =
              surface.xsecs[
                Math.max(
                  0,
                  Math.min(op.index ?? surface.xsecs.length - 1, surface.xsecs.length - 1) -
                    attempt,
                )
              ]
            try {
              created = await call<string>('liveInsertXSecByID', at, String(shape))
              break
            } catch (error) {
              if (attempt === 1) throw error
            }
          }
          await call('liveUpdate')
          const after = (await call<DesignSurface[]>('geomXSecs', id))[surfaceIndex]
          if (!after || after.xsecs.length !== surface.xsecs.length + 1) {
            throw new Error('OpenVSP did not add a section')
          }
          const newId =
            typeof created === 'string' && created ? created : after.xsecs[after.xsecs.length - 1]
          if (!after.xsecs.includes(newId))
            throw new Error('The new section is missing from the geometry')
          readback.push({
            kind: op.kind,
            geometry_id: id,
            section_id: newId,
            parameters: [],
          })
        } else if (op.kind === 'delete_section') {
          const surfaces = await call<DesignSurface[]>('geomXSecs', id)
          const surface = surfaces[op.section.surface_index]
          const target = surface?.xsecs[op.section.section_index]
          if (!target) throw new Error('No such section to delete')
          if (surface.xsecs.length <= 1)
            throw new Error('A geometry must keep at least one section')
          await call('liveDeleteXSecByID', target)
          await call('liveUpdate')
          const after = (await call<DesignSurface[]>('geomXSecs', id))[op.section.surface_index]
          if (!after || after.xsecs.length !== surface.xsecs.length - 1) {
            throw new Error('OpenVSP did not remove the section')
          }
          readback.push({
            kind: op.kind,
            geometry_id: id,
            section_id: target,
            parameters: [],
          })
        } else if (op.kind === 'set_section_shape' && section) {
          const before = await call<number>('liveXSecShape', section)
          if (before !== op.shape) {
            await call('liveChangeXSecShape', section, String(op.shape))
            await call('liveUpdate')
          }
          const after = await call<number>('liveXSecShape', section)
          if (after !== op.shape) {
            throw new Error(
              `OpenVSP kept the station shape as ${after}, asked ${op.shape} ` +
                '(0 point, 1 circle, 2 ellipse, 6/7 airfoil)',
            )
          }
          readback.push({
            kind: op.kind,
            geometry_id: id,
            section_id: section,
            parameters: [],
          })
        } else if (op.kind === 'set_airfoil' && section) {
          if (!/^(?:00|[1-9][1-9])(?:0[1-9]|[1-9][0-9])$/.test(op.naca4))
            throw new Error('Invalid NACA 4-digit designation')
          const fourSeries = 7 // OpenVSP XS_FOUR_SERIES, from the native XSEC_CRV_TYPE enum.
          if ((await call<number>('liveXSecShape', section)) !== fourSeries) {
            await call('liveChangeXSecShape', section, String(fourSeries))
            await call('liveUpdate')
          }
          const station = await sectionId(id, op.section)
          if ((await call<number>('liveXSecShape', station)) !== fourSeries)
            throw new Error('OpenVSP did not adopt the four-series shape')
          const parameters = []
          for (const [name, value] of [
            ['CamberInputFlag', 0],
            ['Camber', Number(op.naca4[0]) / 100],
            ['CamberLoc', Number(op.naca4[1]) / 10 || 0.2],
            ['ThickChord', Number(op.naca4.slice(2)) / 100],
          ] as const)
            parameters.push(...(await setParameter(station, true, { name }, value)))
          // The airfoil shape is verified after all operations, like any other drift.
          airfoilChecks.push({
            geometry: id,
            section: op.section,
            shape: fourSeries,
          })
          readback.push({
            kind: op.kind,
            geometry_id: id,
            section_id: station,
            naca4: op.naca4,
            parameters,
          })
        } else throw new Error('Unsupported design operation')
      }
    } catch (error) {
      const message = error instanceof Error ? error.message : String(error)
      // These are selector errors detected before a write. Collect them in the
      // disposable worker; never serialize, display or publish a partial candidate.
      if (
        op.kind !== 'set_parameter' ||
        !/exists in several groups|is defined per section|Conflicting section selector/.test(
          message,
        )
      )
        throw error
      resolutionErrors.push(`operations[${operationIndex}] ${message}`)
    }
  }
  if (resolutionErrors.length)
    throw new Error(
      `Parameter selection errors (${resolutionErrors.length}): ${resolutionErrors.join(' | ')}`,
    )
}
