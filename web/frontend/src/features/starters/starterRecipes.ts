/**
 * Non-mandatory Starter Library catalog (Phase A M2 · B4):
 *  - All 10 native OpenVSP `.vsppart` custom scripts embedded in `/CustomScripts/`
 *  - 8 reference aircraft configurations (5 procedural + 3 public `.vsp3` reference models)
 *  - Personal user templates saved under `/work/_templates/*.vsp3`
 */
import { useCandidateApply } from '../../agent/candidateApply'
import { useCandidateView } from '../../agent/candidateView'
import { api } from '../../api/client'
import { openWorkspaceModel } from '../../api/openWorkspaceModel'
import {
  persistWorkspaceNow,
  restoreCheckpointModel,
  saveWorkspaceModel,
  wasmRequest,
  workspaceEngineFs,
} from '../../api/wasmEngine'
import { useHistoryStore } from '../../domain/history/historyStore'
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
  categoryZh: string
  categoryEn: string
  nameZh: string
  nameEn: string
  descZh: string
  descEn: string
}

/** Exact 10 native `.vsppart` custom scripts embedded by gen_custom_scripts.py */
export const CUSTOM_VSPPART_CATALOG: CustomPartEntry[] = [
  {
    type: 'TransportFuse',
    categoryZh: '机身',
    categoryEn: 'Fuselage',
    nameZh: '民机机身 (TransportFuse)',
    nameEn: 'Transport Fuselage',
    descZh: '参数化客机/运输机机身（机头、客舱段与尾锥）',
    descEn: 'Parametric airliner/transport fuselage with nose, cabin, and tailcone',
  },
  {
    type: 'Duct',
    categoryZh: '推进',
    categoryEn: 'Propulsion',
    nameZh: '涵道短舱 (Duct)',
    nameEn: 'Annular Duct',
    descZh: '涵道风扇或涡扇进气短舱几何',
    descEn: 'Shrouded fan or annular propulsion duct geometry',
  },
  {
    type: 'PodMan',
    categoryZh: '载荷/人机',
    categoryEn: 'Payload / Crew',
    nameZh: '乘员模型 (PodMan)',
    nameEn: 'Anthropometric Crew (PodMan)',
    descZh: '座舱布置与视野校核用简化人体模型',
    descEn: 'Simplified human occupant model for cabin packaging checks',
  },
  {
    type: 'Seat',
    categoryZh: '载荷/人机',
    categoryEn: 'Payload / Crew',
    nameZh: '单人座椅 (Seat)',
    nameEn: 'Cabin Seat',
    descZh: '单座客舱/驾驶舱座椅几何',
    descEn: 'Single cockpit/cabin seat component for interior layout',
  },
  {
    type: 'SeatGroup',
    categoryZh: '载荷/人机',
    categoryEn: 'Payload / Crew',
    nameZh: '阵列座椅 (SeatGroup)',
    nameEn: 'Seat Group Array',
    descZh: '多排多列客舱座椅阵列',
    descEn: 'Multi-row cabin seating array for transport sizing',
  },
  {
    type: 'Box',
    categoryZh: '结构/舱段',
    categoryEn: 'Structure / Bay',
    nameZh: '参数化舱盒 (Box)',
    nameEn: 'Parametric Box',
    descZh: '电池包、航电舱或货舱包络盒',
    descEn: 'Battery pack, avionics bay, or cargo bounding volume',
  },
  {
    type: 'BoxGroup',
    categoryZh: '结构/舱段',
    categoryEn: 'Structure / Bay',
    nameZh: '阵列舱盒 (BoxGroup)',
    nameEn: 'Box Group Array',
    descZh: '多单元电池/载荷舱阵列',
    descEn: 'Array of modular payload or battery bays',
  },
  {
    type: 'Cone',
    categoryZh: '基础体',
    categoryEn: 'Primitive',
    nameZh: '参数圆锥 (Cone)',
    nameEn: 'Parametric Cone',
    descZh: '整流锥、雷达罩或尾锥基础体',
    descEn: 'Radome, spinner, or fairing cone primitive',
  },
  {
    type: 'Disk',
    categoryZh: '推进',
    categoryEn: 'Propulsion',
    nameZh: '作动盘 (Disk)',
    nameEn: 'Actuator Disk',
    descZh: '旋翼/螺旋桨气动作动盘参考面',
    descEn: 'Rotor/propeller actuator disk reference surface',
  },
  {
    type: 'OnOffExample',
    categoryZh: '示例脚本',
    categoryEn: 'Script Example',
    nameZh: '开关示例部件 (OnOffExample)',
    nameEn: 'On/Off Script Example',
    descZh: 'OpenVSP AngelScript 自定义部件最小示例',
    descEn: 'Minimal OpenVSP AngelScript custom component example',
  },
]

export interface StarterConfig {
  id: string
  categoryZh: string
  categoryEn: string
  nameZh: string
  nameEn: string
  descZh: string
  descEn: string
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
    categoryZh: '通航固定翼',
    categoryEn: 'General Aviation',
    nameZh: '单发通航教练机（翼身尾）',
    nameEn: 'Single-Engine GA Trainer (Wing+Tail+Fuse)',
    descZh: '11 m 展长常规布局（主翼 + 机身 + 平尾 + 垂尾 + 螺旋桨），适合常规概念设计起点',
    descEn: '11 m span conventional layout (Wing, Fuselage, H-Tail, V-Tail, Prop)',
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
    categoryZh: '飞翼构型',
    categoryEn: 'Flying Wing',
    nameZh: '后掠飞翼无人机 (Flying Wing)',
    nameEn: 'Swept Flying Wing UAV',
    descZh: '无尾后掠飞翼布局（大展弦比后掠主翼 + 中心载荷整流罩），演示非常规构型起点',
    descEn: 'Tailless swept flying wing with center payload pod',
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
    categoryZh: 'eVTOL',
    categoryEn: 'eVTOL',
    nameZh: '复合翼 eVTOL（升力+巡航）',
    nameEn: 'Lift+Cruise eVTOL Baseline',
    descZh: '机身 + 高单翼 + 双尾撑 + 4 升力旋翼 + 后推巡航桨，可直接对接多旋翼/悬停与前飞分析',
    descEn: 'Cabin fuselage, high wing, twin booms, 4 lift rotors, and rear pusher prop',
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
    categoryZh: '鸭式布局',
    categoryEn: 'Canard',
    nameZh: '前置鸭翼推进布局 (Canard)',
    nameEn: 'Canard Pusher Aircraft',
    descZh: '前鸭翼 + 后置后掠主翼 + 流线机身，演示非线性构型建模与纵稳配平',
    descEn: 'Forward canard, aft swept main wing, and streamlined fuselage',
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
    categoryZh: '支线双发',
    categoryEn: 'Regional Twin',
    nameZh: '支线双发涡桨/客机基线',
    nameEn: 'Regional Twin Transport',
    descZh: '24 m 展长双发短舱支线客机基线（机身 + 主翼 + 翼吊短舱 + T 尾）',
    descEn: '24 m span twin-nacelle regional transport with high T-tail',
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
    categoryZh: '公开 .vsp3 参考 · SI m',
    categoryEn: 'Public .vsp3 · SI m',
    nameZh: '波音 777-9X 宽体客机 (.vsp3)',
    nameEn: 'Boeing 777-9X Widebody (.vsp3)',
    descZh: '15 部件完整宽体客机参考 .vsp3 模型（展长 71.8m、含短舱/尾翼/翼梢小翼）',
    descEn: '15-component reference widebody airliner .vsp3 model (71.8 m span, nacelles & tails)',
    build: () => loadPublicStarterVsp3('Boeing_777-9x_ref.vsp3'),
  },
  {
    id: 'ref_twin_prop_52',
    categoryZh: '公开 .vsp3 参考 · SI m',
    categoryEn: 'Public .vsp3 · SI m',
    nameZh: '双发通勤螺旋桨机 · 52 部件联动 (.vsp3)',
    nameEn: 'Twin-Prop Commuter · 52-Part Linked (.vsp3)',
    descZh: '52 部件工业级联动参数化参考 .vsp3（含共形油箱、双发短舱螺旋桨与质量点）',
    descEn: '52-component linked parametric commuter .vsp3 with conformal tanks, twin props & mass items',
    build: () => loadPublicStarterVsp3('industrial_52part_linked.vsp3'),
  },
  {
    id: 'ref_ecrm_evtol',
    categoryZh: '公开 .vsp3 参考 · US ft',
    categoryEn: 'Public .vsp3 · US ft',
    nameZh: 'eCRM-002 复合翼 eVTOL (.vsp3)',
    nameEn: 'eCRM-002 Lift+Cruise eVTOL (.vsp3)',
    descZh: '24 部件 NASA/Uber eCRM-002 公开 eVTOL 参考 .vsp3（12 升力旋翼 + 2 巡航推进桨）',
    descEn: '24-component public NASA/Uber eCRM-002 eVTOL .vsp3 (12 lift rotors + 2 cruise props)',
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
