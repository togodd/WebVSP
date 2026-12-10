/**
 * Composable Component Library catalog:
 *  - 6 parametric aerospace functional components (inserted non-destructively via direct WASM calls, <30 ms, zero Pyodide)
 *  - All 10 native OpenVSP `.vsppart` custom scripts embedded in `/CustomScripts/`
 *  - 3 public external `.vsp3` import examples (never procedural toys)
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
  const res = await fetch(url, { cache: 'default' })
  if (!res.ok) {
    throw new Error(`Failed to fetch starter model ${fileName} (HTTP ${res.status})`)
  }
  const bytes = new Uint8Array(await res.arrayBuffer())
  if (!bytes.byteLength) {
    throw new Error(`Starter model ${fileName} is empty`)
  }
  // Sanity-check XML header BEFORE touching transient or live model state so a failed/HTML response never wipes user work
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
  const wantedKeys = new Set(patches.map((p) => `${p.group}:${p.name}`))
  const byKey = new Map<string, string>()
  for (const pid of pids) {
    const meta = await api.geomParm(geomId, pid)
    const key = `${meta.group}:${meta.name}`
    if (wantedKeys.has(key) && !byKey.has(key)) {
      byKey.set(key, pid)
      if (byKey.size === wantedKeys.size) break
    }
  }
  // Apply in exact caller order so Sym_Planar_Flag precedes dependent planform parameters.
  for (const patch of patches) {
    const pid = byKey.get(`${patch.group}:${patch.name}`)
    if (pid) {
      await wasmRequest('PUT', `/parms/${encodeURIComponent(pid)}`, { value: patch.value })
    }
  }
}

async function setWingPlanform(
  geomId: string,
  spec: {
    sym: number
    span: number
    area: number
    taper: number
    sweepDeg: number
    dihedralDeg?: number
    x?: number
    y?: number
    z?: number
    rotateX?: number
  },
) {
  const geomPatches: Array<{ group: string; name: string; value: number }> = [
    { group: 'Sym', name: 'Sym_Planar_Flag', value: spec.sym },
  ]
  if (spec.x !== undefined) geomPatches.push({ group: 'XForm', name: 'X_Rel_Location', value: spec.x })
  if (spec.y !== undefined) geomPatches.push({ group: 'XForm', name: 'Y_Rel_Location', value: spec.y })
  if (spec.z !== undefined) geomPatches.push({ group: 'XForm', name: 'Z_Rel_Location', value: spec.z })
  if (spec.rotateX !== undefined) geomPatches.push({ group: 'XForm', name: 'X_Rel_Rotation', value: spec.rotateX })
  await setGeomParms(geomId, geomPatches)

  // Write active WingGeom XSec_1 drivers directly (Span/Root_Chord/Tip_Chord/Sweep/Dihedral)
  // so TotalArea never rescales TotalSpan and XSec_1 group names are never dropped.
  const surfs = (await wasmRequest('GET', `/geoms/${encodeURIComponent(geomId)}/xsecs`)) as Array<{
    id: string
    xsecs: string[]
  }>
  const xsec1 = surfs?.[0]?.xsecs?.[1]
  if (!xsec1) return
  const semiDiv = spec.sym ? 2 : 1
  const rootChord = (2 * spec.area) / (spec.span * (1 + spec.taper))
  const tipChord = rootChord * spec.taper
  const xsecPatches: Array<{ name: string; value: number }> = [
    { name: 'Span', value: spec.span / semiDiv },
    { name: 'Root_Chord', value: rootChord },
    { name: 'Tip_Chord', value: tipChord },
    { name: 'Sweep_Location', value: 0 },
    { name: 'Sweep', value: spec.sweepDeg },
    { name: 'Dihedral', value: spec.dihedralDeg ?? 0 },
  ]
  const xpids = (await wasmRequest('GET', `/xsecs/${encodeURIComponent(xsec1)}/parms`)) as string[]
  const wantNames = new Set(xsecPatches.map((p) => p.name))
  const byName = new Map<string, string>()
  for (const pid of xpids) {
    const meta = (await wasmRequest(
      'GET',
      `/xsecs/${encodeURIComponent(xsec1)}/parms/${encodeURIComponent(pid)}`,
    )) as { name: string }
    if (wantNames.has(meta.name) && !byName.has(meta.name)) {
      byName.set(meta.name, pid)
      if (byName.size === wantNames.size) break
    }
  }
  for (const patch of xsecPatches) {
    const pid = byName.get(patch.name)
    if (pid) {
      // Use PUT /parms/:pid (SetParmValUpdate) rather than /xsecs/.../parms/... because
      // WingSect::m_SweepLoc (Sweep_Location) is PARM_NOTEQ_TYPE, which xsecSetParm rejects.
      await wasmRequest('PUT', `/parms/${encodeURIComponent(pid)}`, {
        value: patch.value,
      })
    }
  }
}

export interface FunctionalComponentEntry {
  id: string
  categoryKey: I18nKey
  nameKey: I18nKey
  descKey: I18nKey
  /** Non-destructive insertion directly into the active OpenVSP model via native WASM calls (zero Pyodide boot). */
  insert: () => Promise<void>
}

export const FUNCTIONAL_COMPONENTS: FunctionalComponentEntry[] = [
  {
    id: 'aerodynamic_fuselage',
    categoryKey: 'starter.cat.fuselage',
    nameKey: 'starter.comp.fuselage.name',
    descKey: 'starter.comp.fuselage.desc',
    insert: async () => {
      const fuse = await api.addGeom('FUSELAGE')
      if (fuse.id) {
        await setGeomParms(fuse.id, [{ group: 'Design', name: 'Length', value: 7.6 }])
      }
    },
  },
  {
    id: 'swept_wing',
    categoryKey: 'starter.cat.wing',
    nameKey: 'starter.comp.sweptWing.name',
    descKey: 'starter.comp.sweptWing.desc',
    insert: async () => {
      const wing = await api.addGeom('WING')
      if (wing.id) {
        await setWingPlanform(wing.id, {
          sym: 2,
          span: 12.0,
          area: 16.0,
          taper: 0.45,
          sweepDeg: 12,
          dihedralDeg: 2.5,
          x: 2.6,
          z: 0.45,
        })
      }
    },
  },
  {
    id: 't_tail_empennage',
    categoryKey: 'starter.cat.empennage',
    nameKey: 'starter.comp.tTail.name',
    descKey: 'starter.comp.tTail.desc',
    insert: async () => {
      const vSpan = 1.45
      const vSweepDeg = 22
      const vX = 6.2
      const vZ = 0.2
      const vtail = await api.addGeom('WING')
      if (vtail.id) {
        await setWingPlanform(vtail.id, {
          sym: 0,
          span: vSpan,
          area: 1.55,
          taper: 0.55,
          sweepDeg: vSweepDeg,
          dihedralDeg: 0,
          x: vX,
          z: vZ,
          rotateX: 90,
        })
      }
      const htX = vX + vSpan * Math.tan((vSweepDeg * Math.PI) / 180)
      const htZ = vZ + vSpan * 0.96
      const htail = await api.addGeom('WING')
      if (htail.id) {
        await setWingPlanform(htail.id, {
          sym: 2,
          span: 3.4,
          area: 2.6,
          taper: 0.55,
          sweepDeg: 10,
          dihedralDeg: 0,
          x: htX,
          z: htZ,
        })
      }
    },
  },
  {
    id: 'v_tail_empennage',
    categoryKey: 'starter.cat.empennage',
    nameKey: 'starter.comp.vTail.name',
    descKey: 'starter.comp.vTail.desc',
    insert: async () => {
      const vtail = await api.addGeom('WING')
      if (vtail.id) {
        await setWingPlanform(vtail.id, {
          sym: 2,
          span: 3.8,
          area: 2.9,
          taper: 0.55,
          sweepDeg: 18,
          dihedralDeg: 35,
          x: 6.3,
          z: 0.3,
        })
      }
    },
  },
  {
    id: 'wing_nacelle_prop',
    categoryKey: 'starter.cat.propulsion',
    nameKey: 'starter.comp.nacelleProp.name',
    descKey: 'starter.comp.nacelleProp.desc',
    insert: async () => {
      const nac = await api.addGeom('POD')
      if (nac.id) {
        await setGeomParms(nac.id, [
          { group: 'Sym', name: 'Sym_Planar_Flag', value: 2 },
          { group: 'Design', name: 'Length', value: 1.4 },
          { group: 'Design', name: 'FineRatio', value: 4.5 },
          { group: 'XForm', name: 'X_Rel_Location', value: 2.1 },
          { group: 'XForm', name: 'Y_Rel_Location', value: 2.4 },
          { group: 'XForm', name: 'Z_Rel_Location', value: 0.42 },
        ])
      }
      const prop = await api.addGeom('PROP')
      if (prop.id) {
        await setGeomParms(prop.id, [
          { group: 'Sym', name: 'Sym_Planar_Flag', value: 2 },
          { group: 'Design', name: 'Diameter', value: 1.8 },
          { group: 'Design', name: 'NumBlade', value: 3 },
          { group: 'XForm', name: 'X_Rel_Location', value: 2.1 },
          { group: 'XForm', name: 'Y_Rel_Location', value: 2.4 },
          { group: 'XForm', name: 'Z_Rel_Location', value: 0.42 },
          { group: 'XForm', name: 'Z_Rel_Rotation', value: 180 },
        ])
      }
    },
  },
  {
    id: 'internal_payload_bay',
    categoryKey: 'starter.cat.structureBay',
    nameKey: 'starter.comp.payloadBay.name',
    descKey: 'starter.comp.payloadBay.desc',
    insert: async () => {
      const bay = await api.addGeom('Box')
      if (bay.id) {
        await setGeomParms(bay.id, [
          { group: 'Design', name: 'Length', value: 1.8 },
          { group: 'Design', name: 'Width', value: 0.9 },
          { group: 'Design', name: 'Height', value: 0.45 },
          { group: 'XForm', name: 'X_Rel_Location', value: 2.5 },
          { group: 'XForm', name: 'Z_Rel_Location', value: -0.15 },
        ])
      }
    },
  },
]

export const STARTER_CONFIGS: StarterConfig[] = [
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
