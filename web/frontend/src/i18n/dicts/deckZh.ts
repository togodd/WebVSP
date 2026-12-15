import type { DECK_EN } from './deckEn'

/** Engineering deck panes, SVG charts, constraints, performance, envelopes, fidelity (ZH). */
export const DECK_ZH: Record<keyof typeof DECK_EN, string> = {
  // Bottom Engineering Deck chrome
  'deck.ariaLabel': '底部工程面板',
  'deck.resizeAria': '调整底部工程面板高度',
  'deck.collapse': '收起底部面板',
  'deck.expand': '展开底部面板',

  // Model-Coupled Aero & Performance Deck
  'aeroDeck.geomsUnit': '构件',
  'aeroDeck.statusEmpty': '暂无模型',
  'aeroDeck.statusSynced': '已同步当前模型',
  'aeroDeck.candidatePolar': '冻结候选 {sha} · 预览',
  'aeroDeck.statusStale': '模型已变更 · 需重算',
  'aeroDeck.flightConditions': '工况参数',
  'aeroDeck.fieldClass': '飞行器类型',
  'aeroDeck.fieldPropulsion': '动力形式',
  'aeroDeck.fieldVCruise': '巡航速度',
  'aeroDeck.fieldHCruise': '巡航高度',
  'aeroDeck.fieldPower': '装机功率',
  'aeroDeck.class.ga': '通用航空',
  'aeroDeck.class.uav': '无人机',
  'aeroDeck.class.evtol': 'eVTOL / 倾转旋翼',
  'aeroDeck.class.transport': '运输机 / 客机',
  'aeroDeck.class.supersonic': '超音速飞机',
  'aeroDeck.class.glider': '滑翔机',
  'aeroDeck.class.helicopter': '直升机',
  'aeroDeck.prop.electric': '纯电',
  'aeroDeck.prop.fuel': '燃油',
  'aeroDeck.prop.hybrid': '混动',
  'aeroDeck.prop.unpowered': '无动力',
  'aeroDeck.computing': '计算中…',
  'aeroDeck.computeFromModel': '基于当前模型计算',
  'aeroDeck.emptyModelHint': '请先新建、打开或让 AI 生成飞行器模型，气动极曲线与性能包线将自动与当前模型联动。',
  'aeroDeck.cardAero': '气动极曲线与稳定性',
  'aeroDeck.showConvergence': '残差收敛',
  'aeroDeck.hideConvergence': '隐藏收敛',
  'aeroDeck.kpiMaxLd': '最大升阻比',
  'aeroDeck.kpiSm': '静稳定裕度',
  'aeroDeck.noPolarHint': '在左侧 AI 中发起气动分析，或通过菜单「分析 → VSPAERO」运行扫攻角后，此处将自动显示实测极曲线。',
  'aeroDeck.cardPerformance': '当前模型性能包线',
  'aeroDeck.staleDataNote': '当前显示旧快照结果，请点击右上角重新计算',
  'aeroDeck.noPerfHint': '点击右上角「基于当前模型计算」，系统将自动提取当前模型的翼面积、展弦比、质量与阻力并推导性能包线。',
  'aeroDeck.kpiBestGlide': '最佳滑翔比',
  'aeroDeck.kpiMinSink': '最小下沉率',
  'aeroDeck.kpiHoverPower': '悬停功率 (OGE)',
  'aeroDeck.kpiRange': '典型航程',
  'aeroDeck.kpiFerry': '转场航程',
  'aeroDeck.kpiClimb': '海平面爬升率',
  'aeroDeck.kpiCeiling': '实用升限',
  'aeroDeck.chartPayloadRange': '载荷 – 航程包线',
  'aeroDeck.chartClimbCeiling': '爬升率与升限',
  'aeroDeck.chartFlightEnvelope': '飞行速度 – 高度包线',

  // Shared deck form/action chrome

  // Closure Checklist & Vehicle Profile Strip

  // Vehicle classes & propulsion labels

  // Fidelity Disclosure Card
  'fidelity.level.l1Empirical': 'L1 · 经验统计',
  'fidelity.level.l2Conceptual': 'L2 · 概念解析',
  'fidelity.level.l2Surrogate': 'L2 · 代理模型',
  'fidelity.level.l3Inviscid': 'L3 · 无粘势流',
  'fidelity.level.l3Linearized4dof': 'L3 · 线性4DOF',
  'fidelity.validityHint': '适用边界与假设 ▾',
  'fidelity.method': '求解方法：',
  'fidelity.validRegime': '有效范围：',
  'fidelity.assumptions': '核心假设：',
  'fidelity.limitations': '已知局限：',
  'fidelity.reference': '参考文献：',

  // Provenance Tags

  // Constraints & Polar Pane + Drawers

  // Spec metrics & editors

  // Design Tree Pane

  // Envelopes & Modes Pane + Tool Drawers


  // Performance Form & Pane

  // SVG Charts
}
