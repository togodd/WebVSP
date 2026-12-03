import type { A3Event } from './api3'
import type { ReplyPart, ToolRecord } from './transcript'

export type DisplayReplyPart =
  | { kind: 'event'; event: A3Event }
  | { kind: 'tool'; record: ToolRecord }
  | { kind: 'light'; records: ToolRecord[] }

type Localize = (chinese: string, english: string) => string

// Keep the public tools and the registry names emitted in SSE together.
const stages: [names: string[], label: [string, string], fold?: true][] = [
  [['knowledge', 'skill.load', 'kb.search'], ['查阅工程规范与资料', 'Read engineering methods and sources'], true],
  [['tool_contract'], ['核对参数契约', 'Check tool parameters'], true],
  [['vsp_inspect', 'model_inspect', 'geometry_inspect', 'design_candidate_inspect', 'design_candidate_list', 'model.inspect', 'model.read_params'],
    ['读取模型参数', 'Read model parameters'], true],
  [['vsp_base', 'design_new_base', 'design_snapshot'], ['建立隔离副本', 'Prepare isolated model'], true],
  [['asset.list', 'artifact_get', 'analysis_list', 'analysis_get_run', 'operation_get_receipt'],
    ['查阅工程证据', 'Read engineering evidence'], true],
  [['vsp_design', 'vsp_python', 'design_candidate_create', 'design_component_edit'],
    ['构建或修改几何', 'Build or edit geometry']],
  [['vsp_analyze', 'analysis_submit'], ['运行原生分析', 'Run native analysis']],
  [['vsp_trim', 'vsp_trim_solve'], ['求解控制面配平', 'Solve control trim']],
  [['vsp_study', 'vsp_design_study'], ['执行有界设计寻优', 'Run bounded design study']],
  [['vsp_compare', 'design_candidate_compare'], ['对比工程证据', 'Compare engineering evidence']],
  [['vsp_render', 'vsp_render_views'], ['渲染工程四视图', 'Render engineering views']],
  [['flight_mechanics', 'constraint_analysis', 'vsp_mission', 'vsp_dynamic_modes', 'tail_sizing', 'engineering_prior_catalog'],
    ['评估飞行力学与任务', 'Evaluate flight mechanics and mission']],
  [['engineering_math', 'atmosphere', 'calculate', 'hover_power'], ['核算工程参数', 'Calculate engineering values'], true],
  [['task_context', 'task_update'], ['更新任务进度', 'Update task progress'], true],
  [['task_budget'], ['调整任务预算', 'Adjust task budget']],
  [['evidence_verify'], ['核验证据', 'Verify evidence']],
  [['artifact_build_report'], ['汇总工程报告', 'Build engineering report']],
  [['workspace_list', 'workspace_read'], ['查阅工作区文件', 'Read workspace files'], true],
  [['workspace', 'workspace_mkdir', 'workspace_save_candidate', 'workspace_write_text'], ['保存到工作区', 'Save to workspace']],
  [['workspace_plan_change'], ['检查清理范围', 'Check cleanup scope']],
  [['workspace_apply_change'], ['移至回收站', 'Move to trash']],
  [['workspace_restore'], ['恢复文件', 'Restore files']],
  [['design_candidate_apply'], ['应用候选模型', 'Apply candidate model']],
  [['model_open'], ['打开工作区模型', 'Open workspace model']],
  [['memory.propose'], ['记录工程偏好', 'Record engineering preference']],
  [['ask_user'], ['确认设计需求', 'Confirm design requirements']],
]

const toolStages = new Map(stages.flatMap(([names, label, fold]) =>
  names.map(name => [name, { label, fold }] as const)))

export const toolName = (part: ToolRecord) =>
  String(part.call?.payload.tool ?? part.result?.payload.tool ?? '')

export function toolStage(name: string, l: Localize) {
  const label = toolStages.get(name)?.label
  return label ? l(...label) : name
}

export function isFoldable(part: ToolRecord) {
  return part.result?.payload.ok === true && toolStages.get(toolName(part))?.fold === true
}

export function groupReplyParts(parts: ReplyPart[]): DisplayReplyPart[] {
  const groups: DisplayReplyPart[] = []
  let light: ToolRecord[] = []
  const flush = () => {
    if (light.length >= 2) groups.push({ kind: 'light', records: light })
    else if (light[0]) groups.push({ kind: 'tool', record: light[0] })
    light = []
  }
  for (const part of parts) {
    if (part.kind === 'tool' && isFoldable(part)) {
      light.push(part)
      continue
    }
    flush()
    groups.push(part.kind === 'tool' ? { kind: 'tool', record: part } : part)
  }
  flush()
  return groups
}
