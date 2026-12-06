/**
 * Pure Turn Timeline Projection:
 * Transforms flat durable A3Events + ephemeral reasoningSnapshots + stopped partial text
 * into structured ConversationTurns for TurnProcessTimeline + CopilotPanel.
 *
 * ZERO cycles: uses `import type` only, never imports React or stores.
 * Tool vocabulary is aligned 1:1 with agent/backend/app/agent3/model_tools.py.
 */
import type { A3Event, A3QuestionAnswer, A3QuestionOption } from '../../agent/workbench/api3'
import type {
  PartialStopText,
  ReasoningSnapshot,
  ToolProgressEntry,
} from '../agent/agentStore'

export interface ToolSemantics {
  zh: string
  en: string
  categoryZh: string
  categoryEn: string
}

const TOOL_VOCAB: Record<string, ToolSemantics> = {
  // Direct tools
  vsp_python: { zh: '编写并执行建模脚本', en: 'Write & run modeling script', categoryZh: '建模脚本', categoryEn: 'Script' },
  vsp_analyze: { zh: '执行原生工程求解', en: 'Run native analysis', categoryZh: '原生求解', categoryEn: 'Analysis' },
  vsp_edit: { zh: '修改几何参数', en: 'Modify geometry parameters', categoryZh: '参数修改', categoryEn: 'Edit' },
  vsp_study: { zh: '执行参数化研究脚本', en: 'Run parametric study', categoryZh: '参数研究', categoryEn: 'Study' },

  // vsp_inspect actions
  vsp_inspect: { zh: '检查模型与几何', en: 'Inspect model & geometry', categoryZh: '模型检查', categoryEn: 'Inspect' },
  model_inspect: { zh: '读取实时模型结构', en: 'Inspect live model tree', categoryZh: '模型检查', categoryEn: 'Inspect' },
  geometry_inspect: { zh: '检查几何与参数详情', en: 'Inspect geometry & parms', categoryZh: '模型检查', categoryEn: 'Inspect' },
  design_candidate_inspect: { zh: '检查候选方案详情', en: 'Inspect design candidate', categoryZh: '候选检查', categoryEn: 'Candidate' },
  design_candidate_list: { zh: '列出已保存候选方案', en: 'List saved candidates', categoryZh: '候选检查', categoryEn: 'Candidate' },
  vsp_render: { zh: '渲染多视图图像', en: 'Render geometry views', categoryZh: '视图渲染', categoryEn: 'Render' },
  'asset.list': { zh: '列出项目参考资产', en: 'List project assets', categoryZh: '资产检查', categoryEn: 'Assets' },
  artifact_get: { zh: '读取分析产物内容', en: 'Read artifact details', categoryZh: '产物读取', categoryEn: 'Artifact' },
  tool_contract: { zh: '查询工具契约', en: 'Read tool contract', categoryZh: '工具契约', categoryEn: 'Contract' },
  python_api: { zh: '查询 OpenVSP Python API', en: 'Query OpenVSP Python API', categoryZh: 'API 检索', categoryEn: 'API' },

  // vsp_compare actions
  vsp_compare: { zh: '对比设计候选方案', en: 'Compare design candidates', categoryZh: '候选对比', categoryEn: 'Compare' },
  design_candidate_compare: { zh: '对比设计候选方案', en: 'Compare design candidates', categoryZh: '候选对比', categoryEn: 'Compare' },

  // workspace actions
  workspace: { zh: '工作区与基线操作', en: 'Workspace operation', categoryZh: '工作区', categoryEn: 'Workspace' },
  design_snapshot: { zh: '冻结当前模型基线', en: 'Freeze live model snapshot', categoryZh: '基线冻结', categoryEn: 'Snapshot' },
  design_new_base: { zh: '创建空白构型基线', en: 'Create blank design base', categoryZh: '基线创建', categoryEn: 'New base' },
  workspace_list: { zh: '列出工作区文件', en: 'List workspace files', categoryZh: '工作区', categoryEn: 'Workspace' },
  workspace_read: { zh: '读取工作区文件', en: 'Read workspace file', categoryZh: '工作区', categoryEn: 'Workspace' },
  workspace_mkdir: { zh: '创建工作区目录', en: 'Create workspace folder', categoryZh: '工作区', categoryEn: 'Workspace' },
  workspace_save_candidate: { zh: '保存候选方案到工作区', en: 'Save candidate to workspace', categoryZh: '保存候选', categoryEn: 'Save' },
  workspace_write_text: { zh: '写入工作区文件', en: 'Write workspace file', categoryZh: '写入文件', categoryEn: 'Write' },
  workspace_plan_change: { zh: '规划工作区清理', en: 'Plan workspace cleanup', categoryZh: '工作区', categoryEn: 'Workspace' },
  workspace_apply_change: { zh: '执行工作区清理', en: 'Apply workspace cleanup', categoryZh: '工作区', categoryEn: 'Workspace' },
  workspace_restore: { zh: '恢复工作区文件', en: 'Restore workspace file', categoryZh: '工作区', categoryEn: 'Workspace' },
  operation_get_receipt: { zh: '核查写入回执状态', en: 'Check operation receipt', categoryZh: '回执核查', categoryEn: 'Receipt' },
  design_candidate_apply: { zh: '应用候选至实时模型', en: 'Apply candidate to live model', categoryZh: '应用候选', categoryEn: 'Apply' },
  model_open: { zh: '打开模型文件', en: 'Open model file', categoryZh: '打开模型', categoryEn: 'Open' },

  // knowledge actions
  knowledge: { zh: '检索工程知识库', en: 'Search engineering knowledge', categoryZh: '知识检索', categoryEn: 'Knowledge' },
  'vision.run': { zh: '分析工程视图图像', en: 'Analyze visual render', categoryZh: '视觉检查', categoryEn: 'Vision' },
  'skill.load': { zh: '加载专业工程技能', en: 'Load engineering skill', categoryZh: '技能加载', categoryEn: 'Skill' },
  'kb.search': { zh: '检索项目规范与知识库', en: 'Search knowledge base', categoryZh: '知识检索', categoryEn: 'KB Search' },
  'memory.propose': { zh: '提议记录项目长期记忆', en: 'Propose project memory', categoryZh: '记忆沉淀', categoryEn: 'Memory' },

  // design_ledger actions
  design_ledger: { zh: '更新工程设计账本', en: 'Update engineering ledger', categoryZh: '账本闭环', categoryEn: 'Ledger' },
  ledger_get: { zh: '读取工程设计账本', en: 'Read design ledger', categoryZh: '账本读取', categoryEn: 'Ledger' },
  ledger_update: { zh: '更新指标与约束定义', en: 'Update ledger spec & gates', categoryZh: '账本更新', categoryEn: 'Ledger' },
  ledger_buildup: { zh: '计算气动阻力分解', en: 'Compute drag buildup', categoryZh: '阻力分解', categoryEn: 'Drag' },
  ledger_screen: { zh: '执行设计空间约束筛选', en: 'Run constraint screening', categoryZh: '约束筛选', categoryEn: 'Screen' },
  ledger_tradeoff: { zh: '执行多候选帕累托权衡', en: 'Run Pareto tradeoff study', categoryZh: '权衡优化', categoryEn: 'Tradeoff' },
  ledger_airfoil: { zh: '拟合翼型气动特性', en: 'Fit airfoil polars', categoryZh: '翼型分析', categoryEn: 'Airfoil' },
  ledger_loads_weight: { zh: '计算载荷包线与重量配平', en: 'Compute loads & weight', categoryZh: '载荷重量', categoryEn: 'Loads' },
  ledger_dynamics: { zh: '分析飞行动力学模态', en: 'Analyze flight dynamics', categoryZh: '动态模态', categoryEn: 'Dynamics' },
  ledger_bind: { zh: '绑定候选与账本验证数据', en: 'Bind candidate to ledger', categoryZh: '账本绑定', categoryEn: 'Ledger' },
  ledger_import_csv: { zh: '导入外部气动极曲线 CSV', en: 'Import polar CSV', categoryZh: '数据导入', categoryEn: 'Import' },
  ledger_report: { zh: '生成工程评审报告', en: 'Generate engineering report', categoryZh: '评审报告', categoryEn: 'Report' },
}

const ANALYSIS_MODALITIES_ZH: Record<string, string> = {
  vspaero: 'VSPAERO 气动',
  vspaero_sweep: 'VSPAERO 迎角扫掠',
  vspaero_stability: '动静稳定性导数',
  compgeom: '湿面积/体积',
  massprop: '质量特性',
  parasite_drag: '寄生阻力',
  wave_drag: '跨声速波阻',
  planform: '机翼平面参数',
  propeller: '螺旋桨气动',
  airfoil: '翼型分析',
}

const ANALYSIS_MODALITIES_EN: Record<string, string> = {
  vspaero: 'VSPAERO',
  vspaero_sweep: 'VSPAERO Sweep',
  vspaero_stability: 'Stability',
  compgeom: 'CompGeom',
  massprop: 'MassProp',
  parasite_drag: 'Parasite Drag',
  wave_drag: 'Wave Drag',
  planform: 'Planform',
  propeller: 'Propeller',
  airfoil: 'Airfoil',
}

export function describeTool(tool: string, zh: boolean): { title: string; category: string } {
  const hit = TOOL_VOCAB[tool]
  if (hit) {
    return { title: zh ? hit.zh : hit.en, category: zh ? hit.categoryZh : hit.categoryEn }
  }
  return { title: tool, category: tool }
}

export function describeAnalyses(analyses: unknown, zh: boolean): string[] {
  if (!Array.isArray(analyses)) return []
  const dict = zh ? ANALYSIS_MODALITIES_ZH : ANALYSIS_MODALITIES_EN
  return analyses
    .filter((a): a is string => typeof a === 'string' && a.trim().length > 0)
    .map((a) => dict[a.toLowerCase()] ?? a)
}

export type ProcessStep =
  | {
      kind: 'thinking'
      id: string
      seq: number
      text: string
      durationMs: number | null
    }
  | {
      kind: 'tool'
      id: string
      callId: string
      seq: number
      tool: string
      title: string
      category: string
      args: Record<string, unknown>
      code?: string
      analyses: string[]
      status: 'running' | 'ok' | 'error' | 'cancelled'
      startedAt: number
      durationMs: number | null
      summary?: string
      error?: string
      progress?: ToolProgressEntry
    }
  | {
      kind: 'narration'
      id: string
      seq: number
      text: string
    }
  | {
      kind: 'notice'
      id: string
      seq: number
      text: string
    }

export interface TurnQuestionRecord {
  questionId: string
  seq: number
  question: string
  options: A3QuestionOption[]
  status: 'pending' | 'answered' | 'cancelled'
  answerLabels: string[]
  customText?: string
}

export interface ConversationTurn {
  id: string
  startSeq: number
  userText: string | null
  processSteps: ProcessStep[]
  questions: TurnQuestionRecord[]
  finalAnswer: string | null
  isPartialAnswer: boolean
  status: 'running' | 'waiting' | 'done' | 'stopped' | 'error'
  hasReasoning: boolean
  toolCount: number
  failedToolIndex: number | null
  summaryCategories: string[]
  totalDurationMs: number | null
}

function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {}
}

function resolveAnswerLabels(
  options: A3QuestionOption[],
  answer?: A3QuestionAnswer | Record<string, unknown>,
): { labels: string[]; custom?: string } {
  if (!answer) return { labels: [] }
  const rec = asRecord(answer)
  const rawSelected = Array.isArray(rec.selected) ? rec.selected : []
  const labels = rawSelected
    .map((id) => {
      const s = String(id)
      const opt = options.find((o) => o.id === s)
      return opt?.label ?? s
    })
    .filter(Boolean)
  const custom = typeof rec.custom === 'string' && rec.custom.trim() ? rec.custom.trim() : undefined
  return { labels, custom }
}

export function projectConversationTurns(input: {
  events: A3Event[]
  reasoningSnapshots: ReasoningSnapshot[]
  partialStopTexts: PartialStopText[]
  toolProgressByCallId: Record<string, ToolProgressEntry>
  optimisticAnswers: Record<string, A3QuestionAnswer>
  runActive: boolean
  zh: boolean
}): ConversationTurn[] {
  const {
    events,
    reasoningSnapshots,
    partialStopTexts,
    toolProgressByCallId,
    optimisticAnswers,
    runActive,
    zh,
  } = input

  // Slice events into raw turns delimited by user_message
  const buckets: { startSeq: number; userEvent: A3Event | null; items: A3Event[] }[] = []
  let current: { startSeq: number; userEvent: A3Event | null; items: A3Event[] } | null = null

  for (const ev of events) {
    if (ev.type === 'user_message') {
      current = { startSeq: ev.seq, userEvent: ev, items: [] }
      buckets.push(current)
      continue
    }
    if (!current) {
      current = { startSeq: ev.seq, userEvent: null, items: [] }
      buckets.push(current)
    }
    current.items.push(ev)
  }

  return buckets.map((bucket, idx) => {
    const isLastTurn = idx === buckets.length - 1
    const nextStartSeq = idx < buckets.length - 1 ? buckets[idx + 1].startSeq : Number.POSITIVE_INFINITY
    const turnMinSeq = bucket.startSeq
    const turnMaxSeq = nextStartSeq

    const userText = bucket.userEvent
      ? String(asRecord(bucket.userEvent.payload).text ?? asRecord(bucket.userEvent.payload).content ?? '').trim() || null
      : null

    // Collect question_answered in this bucket
    const answersByQid = new Map<string, Record<string, unknown>>()
    for (const ev of bucket.items) {
      if (ev.type === 'question_answered') {
        const p = asRecord(ev.payload)
        const qid = String(p.question_id ?? p.id ?? '')
        if (qid) answersByQid.set(qid, asRecord(p.answer ?? p))
      }
    }

    // Determine whether this turn has a terminal stop/error state
    let terminalStatus: 'done' | 'stopped' | 'error' | null = null
    let lastEventTs = bucket.userEvent ? Date.parse(bucket.userEvent.created_at) : NaN
    const firstTs = bucket.userEvent
      ? Date.parse(bucket.userEvent.created_at)
      : bucket.items[0]
        ? Date.parse(bucket.items[0].created_at)
        : NaN

    // Find max seq across BOTH tool_call and tool_result (excluding ask_user):
    // event_projector emits tool_call (seq N) immediately before accompanying AIMessage prose (seq N+1),
    // followed later by tool_result (seq N+2). Checking > lastToolOrResultSeq AND no running tool ensures
    // mid-turn narration is never mistaken for finalAnswer and never swallows partialStopTexts.
    let lastToolOrResultSeq = -1
    for (const ev of bucket.items) {
      const ts = Date.parse(ev.created_at)
      if (Number.isFinite(ts)) lastEventTs = ts
      if (ev.type === 'tool_call' || ev.type === 'tool_result') {
        const tool = String(asRecord(ev.payload).tool ?? asRecord(ev.payload).name ?? '')
        if (tool !== 'ask_user') lastToolOrResultSeq = Math.max(lastToolOrResultSeq, ev.seq)
      } else if (ev.type === 'run_state') {
        const st = String(asRecord(ev.payload).status ?? '')
        if (st === 'cancelled' || st === 'stopped' || st === 'paused' || st === 'suspended') {
          terminalStatus = 'stopped'
        } else if (st === 'failed' || st === 'error') {
          terminalStatus = 'error'
        } else if (st === 'completed' || st === 'done' || st === 'idle') {
          terminalStatus = 'done'
        }
      } else if (ev.type === 'error') {
        terminalStatus = 'error'
      }
    }

    const processSteps: ProcessStep[] = []
    const toolStepByCallId = new Map<string, Extract<ProcessStep, { kind: 'tool' }>>()
    const questions: TurnQuestionRecord[] = []
    const assistantMessages: { seq: number; text: string; isRuntime: boolean }[] = []

    for (const ev of bucket.items) {
      const p = asRecord(ev.payload)
      if (ev.type === 'reasoning') {
        const text = String(p.text ?? p.content ?? '').trim()
        if (text) {
          processSteps.push({
            kind: 'thinking',
            id: `dur-think:${ev.seq}`,
            seq: ev.seq,
            text,
            durationMs: typeof p.duration_ms === 'number' ? p.duration_ms : null,
          })
        }
      } else if (ev.type === 'tool_call') {
        const tool = String(p.tool ?? p.name ?? '')
        if (!tool || tool === 'ask_user') continue
        const callId = typeof p.call_id === 'string' && p.call_id ? p.call_id : `seq:${ev.seq}`
        const args = asRecord(p.args ?? p.input)
        const { title, category } = describeTool(tool, zh)
        const code = typeof args.code === 'string' && args.code.trim() ? args.code : undefined
        const analyses = tool === 'vsp_analyze' ? describeAnalyses(args.analyses, zh) : []
        const step: Extract<ProcessStep, { kind: 'tool' }> = {
          kind: 'tool',
          id: `tool:${callId}:${ev.seq}`,
          callId,
          seq: ev.seq,
          tool,
          title,
          category,
          args,
          code,
          analyses,
          status: isLastTurn && runActive ? 'running' : 'ok',
          startedAt: Date.parse(ev.created_at) || Date.now(),
          durationMs: null,
          progress: toolProgressByCallId[callId],
        }
        processSteps.push(step)
        toolStepByCallId.set(callId, step)
      } else if (ev.type === 'tool_result') {
        const tool = String(p.tool ?? p.name ?? '')
        if (tool === 'ask_user') continue
        const callId = typeof p.call_id === 'string' && p.call_id ? p.call_id : ''
        const step = callId
          ? toolStepByCallId.get(callId)
          : [...toolStepByCallId.values()].reverse().find((s) => s.tool === tool && s.durationMs === null)
        const data = asRecord(p.data)
        const cancelled = data.code === 'CANCELLED'
        const ok = p.ok !== false
        const status: 'ok' | 'error' | 'cancelled' = cancelled ? 'cancelled' : ok ? 'ok' : 'error'
        const durationMs = typeof p.duration_ms === 'number' ? p.duration_ms : null
        const summary = typeof p.summary === 'string' && p.summary.trim() ? p.summary.trim() : undefined
        const error = !ok && !cancelled ? String(p.error ?? data.message ?? summary ?? 'Tool failed') : undefined
        if (step) {
          step.status = status
          step.durationMs = durationMs
          step.summary = summary
          step.error = error
        } else {
          const { title, category } = describeTool(tool || 'tool', zh)
          processSteps.push({
            kind: 'tool',
            id: `tool-res:${ev.seq}`,
            callId: callId || `seq:${ev.seq}`,
            seq: ev.seq,
            tool: tool || 'tool',
            title,
            category,
            args: {},
            analyses: [],
            status,
            startedAt: Date.parse(ev.created_at) || Date.now(),
            durationMs,
            summary,
            error,
          })
        }
      } else if (ev.type === 'question_requested') {
        const rawList = Array.isArray(p.questions) ? p.questions : [p]
        for (const item of rawList) {
          const q = asRecord(item)
          const qid = String(q.question_id ?? q.id ?? '')
          if (!qid) continue
          const options = Array.isArray(q.options) ? (q.options as A3QuestionOption[]) : []
          const durableAns = answersByQid.get(qid)
          const optAns = optimisticAnswers[qid]
          const resolved = resolveAnswerLabels(options, durableAns ?? optAns)
          const hasAnswer = Boolean(durableAns || optAns)
          const isCancelled =
            !hasAnswer && (!isLastTurn || terminalStatus === 'stopped' || terminalStatus === 'error')
          questions.push({
            questionId: qid,
            seq: ev.seq,
            question: String(q.question ?? q.prompt ?? ''),
            options,
            status: hasAnswer ? 'answered' : isCancelled ? 'cancelled' : 'pending',
            answerLabels: resolved.labels,
            customText: resolved.custom,
          })
        }
      } else if (ev.type === 'assistant_message') {
        const text = String(p.content ?? p.text ?? '').trim()
        if (!text) continue
        const isRuntime = p.source === 'runtime'
        assistantMessages.push({ seq: ev.seq, text, isRuntime })
      }
    }

    // Splice anchored ephemeral reasoning snapshots that belong to this turn
    for (const snap of reasoningSnapshots) {
      if (snap.anchorSeq >= turnMinSeq && snap.anchorSeq < turnMaxSeq) {
        processSteps.push({
          kind: 'thinking',
          id: snap.id,
          seq: snap.anchorSeq - 0.1,
          text: snap.text,
          durationMs: snap.durationMs,
        })
      }
    }

    // Classify assistant_messages: runtime notices -> notice, mid-turn narration -> narration,
    // trailing message strictly after all tool_call & tool_result with no running tool -> finalAnswer
    let finalAnswer: string | null = null
    let isPartialAnswer = false
    const hasRunningTool = [...toolStepByCallId.values()].some((s) => s.status === 'running')
    const nonRuntimeMsgs = assistantMessages.filter((m) => !m.isRuntime)
    const lastNonRuntime = nonRuntimeMsgs.at(-1)
    const hasTrailingFinal =
      Boolean(lastNonRuntime) &&
      !hasRunningTool &&
      lastNonRuntime!.seq > lastToolOrResultSeq

    for (const m of assistantMessages) {
      if (m.isRuntime) {
        processSteps.push({ kind: 'notice', id: `notice:${m.seq}`, seq: m.seq, text: m.text })
      } else if (hasTrailingFinal && m === lastNonRuntime) {
        finalAnswer = m.text
      } else {
        processSteps.push({ kind: 'narration', id: `nar:${m.seq}`, seq: m.seq, text: m.text })
      }
    }

    // If stopped/cancelled with no durable final answer, surface preserved partial streamed text
    if (!finalAnswer) {
      const partial = [...partialStopTexts]
        .reverse()
        .find((ps) => ps.anchorSeq >= turnMinSeq && ps.anchorSeq < turnMaxSeq)
      if (partial) {
        finalAnswer = partial.text
        isPartialAnswer = true
      }
    }

    // Sort all processSteps chronologically
    processSteps.sort((a, b) => a.seq - b.seq)

    // If turn is stopped/error, mark any dangling 'running' tool step as cancelled/error
    if (!isLastTurn || !runActive) {
      for (const step of processSteps) {
        if (step.kind === 'tool' && step.status === 'running') {
          step.status = terminalStatus === 'error' ? 'error' : 'cancelled'
        }
      }
    }

    const toolSteps = processSteps.filter(
      (s): s is Extract<ProcessStep, { kind: 'tool' }> => s.kind === 'tool',
    )
    const hasReasoning = processSteps.some((s) => s.kind === 'thinking')
    const failedIdx = toolSteps.findIndex((s) => s.status === 'error')
    const summaryCategories = Array.from(new Set(toolSteps.map((s) => s.category))).slice(0, 3)

    const hasPendingQuestion = questions.some((q) => q.status === 'pending')
    let status: ConversationTurn['status']
    if (isLastTurn && runActive) {
      status = 'running'
    } else if (hasPendingQuestion) {
      status = 'waiting'
    } else if (terminalStatus === 'stopped' || isPartialAnswer) {
      status = 'stopped'
    } else if (terminalStatus === 'error' || failedIdx >= 0) {
      status = finalAnswer ? 'done' : 'error'
    } else {
      status = 'done'
    }

    // Duration: prefer wall time between turn start & last event; fallback to sum of tool + thinking durations
    let totalDurationMs: number | null = null
    if (Number.isFinite(firstTs) && Number.isFinite(lastEventTs) && lastEventTs >= firstTs) {
      totalDurationMs = lastEventTs - firstTs
    }
    if (!totalDurationMs || totalDurationMs <= 0) {
      const summed = processSteps.reduce((acc, s) => {
        if ((s.kind === 'tool' || s.kind === 'thinking') && typeof s.durationMs === 'number') {
          return acc + s.durationMs
        }
        return acc
      }, 0)
      if (summed > 0) totalDurationMs = summed
    }

    return {
      id: `turn:${bucket.startSeq}`,
      startSeq: bucket.startSeq,
      userText,
      processSteps,
      questions,
      finalAnswer,
      isPartialAnswer,
      status,
      hasReasoning,
      toolCount: toolSteps.length,
      failedToolIndex: failedIdx >= 0 ? failedIdx + 1 : null,
      summaryCategories,
      totalDurationMs,
    }
  })
}
