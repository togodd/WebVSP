/**
 * Non-mandatory Starter Library catalog (Phase A M2 · B4):
 *  - All 10 native OpenVSP `.vsppart` custom scripts embedded in `/CustomScripts/`
 *  - 8 reference aircraft configurations (5 procedural + 3 public `.vsp3` reference models)
 *  - Personal user templates saved under `/work/_templates/*.vsp3`
 */
import { useCandidateApply } from '../../agent/candidateApply'
import { useCandidateView } from '../../agent/candidateView'
import { api } from '../../api/client'
import { openWorkspaceModel } from '../../workspace/openWorkspaceModel'
import {
  persistWorkspaceNow,
  restoreCheckpointModel,
  saveWorkspaceModel,
  wasmRequest,
  workspaceEngineFs,
} from '../../api/wasmEngine'
import { useHistoryStore } from '../../domain/history/historyStore'
import type { I18nKey } from '../../i18n'
import { useStore } from '../../store'
import { useViewer } from '../../viewer/store'
import { useWorkspaceFiles } from '../../workspace/store'

export function resetTransientModelState(): void {
  useViewer.getState().close()
  useCandidateView.getState().clear()
  useCandidateApply.getState().clearUndo()
  useHistoryStore.getState().clearCheckpoints()
}

async function loadPublicStarterVsp3(fileName: string): Promise<void> {
  const base = import.meta.env.BASE_URL || './'
  const url = `${base.endsWith('/') ? base : `${base}/`}starters/${encodeURIComponent(fileName)}`
  const res = await fetch(url, { cache: 'no-cache' })
  if (!res.ok) {
    throw new Error(`Failed to fetch starter model ${fileName} (HTTP ${res.status})`)
  }
  const bytes = new Uint8Array(await res.arrayBuffer())
  if (!bytes.byteLength) {
    throw new Error(`Starter model ${fileName} is empty`)
  }
  // Sanity-check XML header BEFORE touching the live model so an HTML 200 error page cannot wipe user work
  const head = new TextDecoder('utf-8', { fatal: false }).decode(bytes.subarray(0, 256)).trimStart()
  if (!head.startsWith('<?xml') && !head.includes('<Vsp_Geometry')) {
    throw new Error(`Starter model ${fileName} is not a valid OpenVSP .vsp3 XML document`)
  }
  resetTransientModelState()
  await restoreCheckpointModel(bytes, fileName)
}

export interface CustomPartEntry {
  type: string
  categoryKey: I18nKey
  nameKey: I18nKey
  descKey: I18nKey
}

/** Exact 10 native `.vsppart` custom scripts embedded by gen_custom_scripts.py */
export const CUSTOM_VSPPART_CATALOG: CustomPartEntry[] = [
  {
    type: 'TransportFuse',
    categoryKey: 'starter.cat.fuselage',
    nameKey: 'starter.part.transportFuse.name',
    descKey: 'starter.part.transportFuse.desc',
  },
  {
    type: 'Duct',
    categoryKey: 'starter.cat.propulsion',
    nameKey: 'starter.part.duct.name',
    descKey: 'starter.part.duct.desc',
  },
  {
    type: 'PodMan',
    categoryKey: 'starter.cat.payloadCrew',
    nameKey: 'starter.part.podMan.name',
    descKey: 'starter.part.podMan.desc',
  },
  {
    type: 'Seat',
    categoryKey: 'starter.cat.payloadCrew',
    nameKey: 'starter.part.seat.name',
    descKey: 'starter.part.seat.desc',
  },
  {
    type: 'SeatGroup',
    categoryKey: 'starter.cat.payloadCrew',
    nameKey: 'starter.part.seatGroup.name',
    descKey: 'starter.part.seatGroup.desc',
  },
  {
    type: 'Box',
    categoryKey: 'starter.cat.structureBay',
    nameKey: 'starter.part.box.name',
    descKey: 'starter.part.box.desc',
  },
  {
    type: 'BoxGroup',
    categoryKey: 'starter.cat.structureBay',
    nameKey: 'starter.part.boxGroup.name',
    descKey: 'starter.part.boxGroup.desc',
  },
  {
    type: 'Cone',
    categoryKey: 'starter.cat.primitive',
    nameKey: 'starter.part.cone.name',
    descKey: 'starter.part.cone.desc',
  },
  {
    type: 'Disk',
    categoryKey: 'starter.cat.propulsion',
    nameKey: 'starter.part.disk.name',
    descKey: 'starter.part.disk.desc',
  },
  {
    type: 'OnOffExample',
    categoryKey: 'starter.cat.scriptExample',
    nameKey: 'starter.part.onOffExample.name',
    descKey: 'starter.part.onOffExample.desc',
  },
]

export interface StarterConfig {
  id: string
  categoryKey: I18nKey
  nameKey: I18nKey
  descKey: I18nKey
  build: () => Promise<void>
}

async function setGeomParms(geomId: string, patches: Array<{ group: string; name: string; value: number }>) {
  const pids = await api.geomParmIds(geomId)
  const want = new Map(patches.map((p) => [`${p.group}:${p.name}`, p.value]))
  for (const pid of pids) {
    const meta = await api.geomParm(geomId, pid)
    const key = `${meta.group}:${meta.name}`
    const val = want.get(key)
    if (val !== undefined) {
      await wasmRequest('PUT', `/parms/${encodeURIComponent(pid)}`, { value: val })
      want.delete(key)
      if (!want.size) break
    }
  }
}

export const STARTER_CONFIGS: StarterConfig[] = [
  {
    id: 'ga_trainer',
    categoryKey: 'starter.config.gaTrainer.category',
    nameKey: 'starter.config.gaTrainer.name',
    descKey: 'starter.config.gaTrainer.desc',
    build: async () => {
      await wasmRequest('POST', '/file/new')
      const fuse = await api.addGeom('FUSELAGE')
      if (fuse.id) await setGeomParms(fuse.id, [{ group: 'Design', name: 'Length', value: 8.2 }])
      const wing = await api.addGeom('WING')
      if (wing.id) {
        await setGeomParms(wing.id, [
          { group: 'WingGeom', name: 'TotalSpan', value: 11.0 },
          { group: 'WingGeom', name: 'TotalArea', value: 16.2 },
          { group: 'XForm', name: 'X_Rel_Location', value: 2.3 },
          { group: 'XForm', name: 'Z_Rel_Location', value: 0.45 },
        ])
      }
      const htail = await api.addGeom('WING')
      if (htail.id) {
        await setGeomParms(htail.id, [
          { group: 'WingGeom', name: 'TotalSpan', value: 3.4 },
          { group: 'WingGeom', name: 'TotalArea', value: 3.1 },
          { group: 'XForm', name: 'X_Rel_Location', value: 6.8 },
          { group: 'XForm', name: 'Z_Rel_Location', value: 0.15 },
        ])
      }
      const vtail = await api.addGeom('WING')
      if (vtail.id) {
        await setGeomParms(vtail.id, [
          { group: 'Sym', name: 'Sym_Planar_Flag', value: 0 },
          { group: 'WingGeom', name: 'TotalSpan', value: 1.55 },
          { group: 'WingGeom', name: 'TotalArea', value: 1.8 },
          { group: 'XForm', name: 'X_Rel_Location', value: 6.5 },
          { group: 'XForm', name: 'X_Rel_Rotation', value: 90 },
          { group: 'XForm', name: 'Z_Rel_Location', value: 0.25 },
        ])
      }
    },
  },
  {
    id: 'flying_wing_uav',
    categoryKey: 'starter.config.flyingWingUav.category',
    nameKey: 'starter.config.flyingWingUav.name',
    descKey: 'starter.config.flyingWingUav.desc',
    build: async () => {
      await wasmRequest('POST', '/file/new')
      const wing = await api.addGeom('WING')
      if (wing.id) {
        await setGeomParms(wing.id, [
          { group: 'WingGeom', name: 'TotalSpan', value: 14.0 },
          { group: 'WingGeom', name: 'TotalArea', value: 22.0 },
          { group: 'XSec_1', name: 'Sweep', value: 28 },
          { group: 'XSec_1', name: 'Taper', value: 0.35 },
          { group: 'XSec_1', name: 'Twist', value: -4.0 },
        ])
      }
      const pod = await api.addGeom('POD')
      if (pod.id) {
        await setGeomParms(pod.id, [
          { group: 'Design', name: 'Length', value: 3.2 },
          { group: 'Design', name: 'FineRatio', value: 5.5 },
          { group: 'XForm', name: 'X_Rel_Location', value: -0.4 },
        ])
      }
    },
  },
  {
    id: 'evtol_lift_cruise',
    categoryKey: 'starter.config.evtolLiftCruise.category',
    nameKey: 'starter.config.evtolLiftCruise.name',
    descKey: 'starter.config.evtolLiftCruise.desc',
    build: async () => {
      await wasmRequest('POST', '/file/new')
      const fuse = await api.addGeom('FUSELAGE')
      if (fuse.id) await setGeomParms(fuse.id, [{ group: 'Design', name: 'Length', value: 6.5 }])
      const wing = await api.addGeom('WING')
      if (wing.id) {
        await setGeomParms(wing.id, [
          { group: 'WingGeom', name: 'TotalSpan', value: 12.0 },
          { group: 'WingGeom', name: 'TotalArea', value: 14.4 },
          { group: 'XForm', name: 'X_Rel_Location', value: 2.2 },
          { group: 'XForm', name: 'Z_Rel_Location', value: 0.65 },
        ])
      }
      const boom = await api.addGeom('POD')
      if (boom.id) {
        await setGeomParms(boom.id, [
          { group: 'Sym', name: 'Sym_Planar_Flag', value: 2 },
          { group: 'Design', name: 'Length', value: 5.8 },
          { group: 'Design', name: 'FineRatio', value: 20 },
          { group: 'XForm', name: 'X_Rel_Location', value: 0.8 },
          { group: 'XForm', name: 'Y_Rel_Location', value: 2.3 },
          { group: 'XForm', name: 'Z_Rel_Location', value: 0.55 },
        ])
      }
      const frontRotor = await api.addGeom('PROP')
      if (frontRotor.id) {
        await setGeomParms(frontRotor.id, [
          { group: 'Sym', name: 'Sym_Planar_Flag', value: 2 },
          { group: 'Design', name: 'Diameter', value: 2.0 },
          { group: 'XForm', name: 'X_Rel_Location', value: 1.0 },
          { group: 'XForm', name: 'Y_Rel_Location', value: 2.3 },
          { group: 'XForm', name: 'Z_Rel_Location', value: 0.9 },
          { group: 'XForm', name: 'Y_Rel_Rotation', value: -90 },
        ])
      }
      const rearRotor = await api.addGeom('PROP')
      if (rearRotor.id) {
        await setGeomParms(rearRotor.id, [
          { group: 'Sym', name: 'Sym_Planar_Flag', value: 2 },
          { group: 'Design', name: 'Diameter', value: 2.0 },
          { group: 'XForm', name: 'X_Rel_Location', value: 4.9 },
          { group: 'XForm', name: 'Y_Rel_Location', value: 2.3 },
          { group: 'XForm', name: 'Z_Rel_Location', value: 0.9 },
          { group: 'XForm', name: 'Y_Rel_Rotation', value: -90 },
        ])
      }
    },
  },
  {
    id: 'canard_pusher',
    categoryKey: 'starter.config.canardPusher.category',
    nameKey: 'starter.config.canardPusher.name',
    descKey: 'starter.config.canardPusher.desc',
    build: async () => {
      await wasmRequest('POST', '/file/new')
      const fuse = await api.addGeom('FUSELAGE')
      if (fuse.id) await setGeomParms(fuse.id, [{ group: 'Design', name: 'Length', value: 7.6 }])
      const canard = await api.addGeom('WING')
      if (canard.id) {
        await setGeomParms(canard.id, [
          { group: 'WingGeom', name: 'TotalSpan', value: 4.2 },
          { group: 'WingGeom', name: 'TotalArea', value: 2.4 },
          { group: 'XForm', name: 'X_Rel_Location', value: 1.2 },
          { group: 'XForm', name: 'Z_Rel_Location', value: 0.1 },
        ])
      }
      const mainWing = await api.addGeom('WING')
      if (mainWing.id) {
        await setGeomParms(mainWing.id, [
          { group: 'WingGeom', name: 'TotalSpan', value: 10.6 },
          { group: 'WingGeom', name: 'TotalArea', value: 12.8 },
          { group: 'XSec_1', name: 'Sweep', value: 22 },
          { group: 'XForm', name: 'X_Rel_Location', value: 4.2 },
        ])
      }
    },
  },
  {
    id: 'regional_twin',
    categoryKey: 'starter.config.regionalTwin.category',
    nameKey: 'starter.config.regionalTwin.name',
    descKey: 'starter.config.regionalTwin.desc',
    build: async () => {
      await wasmRequest('POST', '/file/new')
      const fuse = await api.addGeom('FUSELAGE')
      if (fuse.id) await setGeomParms(fuse.id, [{ group: 'Design', name: 'Length', value: 22.5 }])
      const wing = await api.addGeom('WING')
      if (wing.id) {
        await setGeomParms(wing.id, [
          { group: 'WingGeom', name: 'TotalSpan', value: 24.5 },
          { group: 'WingGeom', name: 'TotalArea', value: 54.0 },
          { group: 'XSec_1', name: 'Taper', value: 0.48 },
          { group: 'XForm', name: 'X_Rel_Location', value: 8.8 },
          { group: 'XForm', name: 'Z_Rel_Location', value: 1.2 },
        ])
      }
      const nacelle = await api.addGeom('POD')
      if (nacelle.id) {
        await setGeomParms(nacelle.id, [
          { group: 'Sym', name: 'Sym_Planar_Flag', value: 2 },
          { group: 'Design', name: 'Length', value: 4.2 },
          { group: 'Design', name: 'FineRatio', value: 5.0 },
          { group: 'XForm', name: 'X_Rel_Location', value: 7.8 },
          { group: 'XForm', name: 'Y_Rel_Location', value: 4.1 },
          { group: 'XForm', name: 'Z_Rel_Location', value: 1.0 },
        ])
      }
      const vtail = await api.addGeom('WING')
      if (vtail.id) {
        await setGeomParms(vtail.id, [
          { group: 'Sym', name: 'Sym_Planar_Flag', value: 0 },
          { group: 'WingGeom', name: 'TotalSpan', value: 4.4 },
          { group: 'WingGeom', name: 'TotalArea', value: 11.0 },
          { group: 'XSec_1', name: 'Sweep', value: 32 },
          { group: 'XForm', name: 'X_Rel_Location', value: 18.2 },
          { group: 'XForm', name: 'X_Rel_Rotation', value: 90 },
          { group: 'XForm', name: 'Z_Rel_Location', value: 1.0 },
        ])
      }
      const htail = await api.addGeom('WING')
      if (htail.id) {
        await setGeomParms(htail.id, [
          { group: 'WingGeom', name: 'TotalSpan', value: 7.4 },
          { group: 'WingGeom', name: 'TotalArea', value: 12.2 },
          { group: 'XForm', name: 'X_Rel_Location', value: 20.6 },
          { group: 'XForm', name: 'Z_Rel_Location', value: 5.2 },
        ])
      }
    },
  },
  {
    id: 'ref_b777_9x',
    categoryKey: 'starter.config.refB7779x.category',
    nameKey: 'starter.config.refB7779x.name',
    descKey: 'starter.config.refB7779x.desc',
    build: () => loadPublicStarterVsp3('Boeing_777-9x_ref.vsp3'),
  },
  {
    id: 'ref_twin_prop_52',
    categoryKey: 'starter.config.refTwinProp52.category',
    nameKey: 'starter.config.refTwinProp52.name',
    descKey: 'starter.config.refTwinProp52.desc',
    build: () => loadPublicStarterVsp3('industrial_52part_linked.vsp3'),
  },
  {
    id: 'ref_ecrm_evtol',
    categoryKey: 'starter.config.refEcrmEvtol.category',
    nameKey: 'starter.config.refEcrmEvtol.name',
    descKey: 'starter.config.refEcrmEvtol.desc',
    build: () => loadPublicStarterVsp3('uber2.vsp3'),
  },
]

export const PERSONAL_TEMPLATES_DIR = '/work/_templates'

export interface PersonalTemplate {
  name: string
  path: string
  size: number
}

export async function listPersonalTemplates(): Promise<PersonalTemplate[]> {
  const fs = await workspaceEngineFs()
  if (!fs.analyzePath(PERSONAL_TEMPLATES_DIR).exists) return []
  const items: PersonalTemplate[] = []
  for (const name of fs.readdir(PERSONAL_TEMPLATES_DIR)) {
    if (name === '.' || name === '..' || !/\.vsp3$/i.test(name)) continue
    const path = `${PERSONAL_TEMPLATES_DIR}/${name}`
    const st = fs.stat(path)
    if (fs.isFile(st.mode)) items.push({ name, path, size: st.size })
  }
  return items.sort((a, b) => a.name.localeCompare(b.name))
}

export async function saveCurrentAsPersonalTemplate(rawName: string): Promise<PersonalTemplate> {
  const stem =
    rawName
      .trim()
      .replace(/\.vsp3$/i, '')
      .replace(/[^A-Za-z0-9._-]+/g, '_')
      .replace(/^[._-]+|[._-]+$/g, '') || `template_${Date.now()}`
  const fs = await workspaceEngineFs()
  fs.mkdirTree(PERSONAL_TEMPLATES_DIR)
  const path = `${PERSONAL_TEMPLATES_DIR}/${stem}.vsp3`
  await saveWorkspaceModel(path)
  await persistWorkspaceNow().catch(() => {})
  void useWorkspaceFiles.getState().refresh(true)
  const st = fs.stat(path)
  return { name: `${stem}.vsp3`, path, size: st.size }
}

export async function openPersonalTemplate(path: string): Promise<void> {
  await openWorkspaceModel(path)
  useStore.getState().refitAll()
}

export async function deletePersonalTemplate(path: string): Promise<void> {
  const fs = await workspaceEngineFs()
  fs.unlink(path)
  await persistWorkspaceNow().catch(() => {})
  void useWorkspaceFiles.getState().refresh(true)
}
