import type { EngineCall } from './engineTypes'
import type { DesignGeometry, DesignParameter, DesignSurface } from './types'
import { finite, packet } from './utils'
export type Model = { geoms: DesignGeometry[] }

export function createModelQueries(call: EngineCall) {
  const getParm = (parm: string) => call<DesignParameter>('liveParmInfo', parm)
  async function getParms(ids: string[]) {
    const rows: DesignParameter[] = []
    for (let index = 0; index < ids.length; index += 256) {
      rows.push(...await call<DesignParameter[]>('batchParmInfo', packet(...ids.slice(index, index + 256))))
    }
    return rows
  }
  const api = <T>(name: string, shape: string, ...args: (number | string)[]) =>
    call<T>('liveApi', name, `${shape}\x1f${packet(...args)}`)
  async function containerId(name: string) {
    if (name === 'VSPAEROSettings') return sweepSettingContainer()
    const ids = await api<string[]>('FindContainersWithName', 'Vs', name)
    if (ids.length !== 1) throw new Error(`Container name ${name} matched ${ids.length} containers; inspect and use its exact ID`)
    return ids[0]
  }
  const containerParms = async (id: string) => getParms(await api<string[]>('FindContainerParmIDs', 'Vs', id))
  async function geometryTree(): Promise<Model> {
    const { geoms } = await call<Model>('model')
    return {
      geoms: geoms.map(({ id, type, name, parent }) => ({
        id,
        type,
        name,
        parent,
      })),
    }
  }

  /** The tree plus each part's model-space origin: placement is a design decision. */
  async function geometryTreeWithOrigins(): Promise<Model> {
    const { geoms } = await geometryTree()
    const origins = await Promise.all(
      geoms.slice(0, 64).map(async (geom) => {
        try {
          const value = await call<[number, number, number]>('origin', geom.id)
          return Array.isArray(value) && value.length === 3 && value.every(finite)
            ? (value as [number, number, number])
            : undefined
        } catch {
          return undefined
        }
      }),
    )
    return {
      geoms: geoms.map((geom, index) => ({ ...geom, origin: origins[index] })),
    }
  }
  const getSurfaces = (id: string) => call<DesignSurface[]>('geomXSecs', id)
  const parameterIds = (owner: string, section?: string) =>
    call<string[]>(section ? 'xsecParmIDs' : 'geomParmIDs', section ?? owner)
  const sweepConfigKeys = [
    'MachStart',
    'BetaStart',
    'ReCref',
    'Vinf',
    'Rho',
    'Sref',
    'bref',
    'cref',
    'Xcg',
    'Ycg',
    'Zcg',
    'WakeNumIter',
    'RefFlag',
  ]
  async function sweepSettingContainer() {
    return call<string>('liveVSPAEROSettingsID')
  }
  async function settingParm(container: string, key: string) {
    const id = await call<string>('liveParmFind', container, `VSPAERO\x1f${key}`)
    if (!id) {
      throw new Error(
        `OpenVSP does not expose native VSPAERO parameter ${key}. ` +
        'Valid native VSPAERO setting keys include: Sref, bref, cref, Xcg, Ycg, Zcg, Vinf, Rho, MachStart, BetaStart, ReCref, RefFlag, GeomSet, ThinGeomSet, Symmetry, WakeNumIter, NumWakeNodes.',
      )
    }
    return getParm(id)
  }

  return {
    call,
    getParm,
    getParms,
    api,
    containerId,
    containerParms,
    geometryTree,
    geometryTreeWithOrigins,
    getSurfaces,
    parameterIds,
    sweepConfigKeys,
    sweepSettingContainer,
    settingParm,
  }
}
export type ModelQueries = ReturnType<typeof createModelQueries>
