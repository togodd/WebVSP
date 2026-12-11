/**
 * Pure Turn Timeline Projection:
 * Transforms flat durable A3Events + ephemeral reasoningSnapshots + stopped partial text
 * into structured ConversationTurns for TurnProcessTimeline + CopilotPanel.
 *
 * ZERO cycles: uses `import type` only, never imports React or stores.
 * Tool vocabulary is aligned 1:1 with agent/backend/app/agent3/model_tools.py.
 */
import type { A3Event, A3QuestionAnswer, A3QuestionOption } from '../../agent/workbench/api3'
import { translate, type I18nKey, type Locale } from '../../i18n'
import { asRecord } from '../../lib/records'
import type {
  PartialStopText,
  ReasoningSnapshot,
  ToolProgressEntry,
} from '../agent/agentStore'

const TOOL_KEYS: Record<string, { titleKey: I18nKey; categoryKey: I18nKey }> = {
  // v5 atomic primitives
  run_python: { titleKey: 'turn.tool.run_python', categoryKey: 'turn.cat.script' },
  fs_read: { titleKey: 'turn.tool.fs_read', categoryKey: 'turn.cat.workspace' },
  fs_write: { titleKey: 'turn.tool.fs_write', categoryKey: 'turn.cat.write' },
  ask_user: { titleKey: 'turn.tool.ask_user', categoryKey: 'turn.cat.inspect' },

  // Direct / legacy tools (kept so historical threads render cleanly)
  vsp_python: { titleKey: 'turn.tool.vsp_python', categoryKey: 'turn.cat.script' },
  vsp_analyze: { titleKey: 'turn.tool.vsp_analyze', categoryKey: 'turn.cat.analysis' },
  vsp_edit: { titleKey: 'turn.tool.vsp_edit', categoryKey: 'turn.cat.edit' },
  vsp_study: { titleKey: 'turn.tool.vsp_study', categoryKey: 'turn.cat.study' },

  // vsp_inspect actions
  vsp_inspect: { titleKey: 'turn.tool.vsp_inspect', categoryKey: 'turn.cat.inspect' },
  model_inspect: { titleKey: 'turn.tool.model_inspect', categoryKey: 'turn.cat.inspect' },
  geometry_inspect: { titleKey: 'turn.tool.geometry_inspect', categoryKey: 'turn.cat.inspect' },
  design_candidate_inspect: { titleKey: 'turn.tool.design_candidate_inspect', categoryKey: 'turn.cat.candidate' },
  design_candidate_list: { titleKey: 'turn.tool.design_candidate_list', categoryKey: 'turn.cat.candidate' },
  vsp_render: { titleKey: 'turn.tool.vsp_render', categoryKey: 'turn.cat.render' },
  'asset.list': { titleKey: 'turn.tool.asset_list', categoryKey: 'turn.cat.assets' },
  artifact_get: { titleKey: 'turn.tool.artifact_get', categoryKey: 'turn.cat.artifact' },
  tool_contract: { titleKey: 'turn.tool.tool_contract', categoryKey: 'turn.cat.contract' },
  python_api: { titleKey: 'turn.tool.python_api', categoryKey: 'turn.cat.api' },

  // vsp_compare actions
  vsp_compare: { titleKey: 'turn.tool.vsp_compare', categoryKey: 'turn.cat.compare' },
  design_candidate_compare: { titleKey: 'turn.tool.design_candidate_compare', categoryKey: 'turn.cat.compare' },

  // workspace actions
  workspace: { titleKey: 'turn.tool.workspace', categoryKey: 'turn.cat.workspace' },
  design_snapshot: { titleKey: 'turn.tool.design_snapshot', categoryKey: 'turn.cat.snapshot' },
  design_new_base: { titleKey: 'turn.tool.design_new_base', categoryKey: 'turn.cat.newBase' },
  workspace_list: { titleKey: 'turn.tool.workspace_list', categoryKey: 'turn.cat.workspace' },
  workspace_read: { titleKey: 'turn.tool.workspace_read', categoryKey: 'turn.cat.workspace' },
  workspace_mkdir: { titleKey: 'turn.tool.workspace_mkdir', categoryKey: 'turn.cat.workspace' },
  workspace_save_candidate: { titleKey: 'turn.tool.workspace_save_candidate', categoryKey: 'turn.cat.save' },
  workspace_write_text: { titleKey: 'turn.tool.workspace_write_text', categoryKey: 'turn.cat.write' },
  workspace_plan_change: { titleKey: 'turn.tool.workspace_plan_change', categoryKey: 'turn.cat.workspace' },
  workspace_apply_change: { titleKey: 'turn.tool.workspace_apply_change', categoryKey: 'turn.cat.workspace' },
  workspace_restore: { titleKey: 'turn.tool.workspace_restore', categoryKey: 'turn.cat.workspace' },
  operation_get_receipt: { titleKey: 'turn.tool.operation_get_receipt', categoryKey: 'turn.cat.receipt' },
  design_candidate_apply: { titleKey: 'turn.tool.design_candidate_apply', categoryKey: 'turn.cat.apply' },
  model_open: { titleKey: 'turn.tool.model_open', categoryKey: 'turn.cat.open' },

  // knowledge actions
  knowledge: { titleKey: 'turn.tool.knowledge', categoryKey: 'turn.cat.knowledge' },
  'vision.run': { titleKey: 'turn.tool.vision_run', categoryKey: 'turn.cat.vision' },
  'skill.load': { titleKey: 'turn.tool.skill_load', categoryKey: 'turn.cat.skill' },
  'kb.search': { titleKey: 'turn.tool.kb_search', categoryKey: 'turn.cat.kbSearch' },
  'memory.propose': { titleKey: 'turn.tool.memory_propose', categoryKey: 'turn.cat.memory' },

  // design_ledger actions
  design_ledger: { titleKey: 'turn.tool.design_ledger', categoryKey: 'turn.cat.ledgerClose' },
  ledger_get: { titleKey: 'turn.tool.ledger_get', categoryKey: 'turn.cat.ledgerRead' },
  ledger_update: { titleKey: 'turn.tool.ledger_update', categoryKey: 'turn.cat.ledgerUpdate' },
  ledger_buildup: { titleKey: 'turn.tool.ledger_buildup', categoryKey: 'turn.cat.drag' },
  ledger_screen: { titleKey: 'turn.tool.ledger_screen', categoryKey: 'turn.cat.screen' },
  ledger_tradeoff: { titleKey: 'turn.tool.ledger_tradeoff', categoryKey: 'turn.cat.tradeoff' },
  ledger_sweep: { titleKey: 'turn.tool.ledger_sweep', categoryKey: 'turn.cat.sweep' },
  ledger_airfoil: { titleKey: 'turn.tool.ledger_airfoil', categoryKey: 'turn.cat.airfoil' },
  ledger_loads_weight: { titleKey: 'turn.tool.ledger_loads_weight', categoryKey: 'turn.cat.loads' },
  ledger_dynamics: { titleKey: 'turn.tool.ledger_dynamics', categoryKey: 'turn.cat.dynamics' },
  ledger_bind: { titleKey: 'turn.tool.ledger_bind', categoryKey: 'turn.cat.ledgerBind' },
  ledger_import_csv: { titleKey: 'turn.tool.ledger_import_csv', categoryKey: 'turn.cat.import' },
  ledger_report: { titleKey: 'turn.tool.ledger_report', categoryKey: 'turn.cat.report' },
}

const ANALYSIS_KEYS: Record<string, I18nKey> = {
  vspaero: 'turn.analysis.vspaero',
  vspaero_sweep: 'turn.analysis.vspaero_sweep',
  vspaero_stability: 'turn.analysis.vspaero_stability',
  compgeom: 'turn.analysis.compgeom',
  massprop: 'turn.analysis.massprop',
  comp_mass: 'turn.analysis.comp_mass',
  parasite_drag: 'turn.analysis.parasite_drag',
  wave_drag: 'turn.analysis.wave_drag',
  blade_element: 'turn.analysis.blade_element',
  geometry_check: 'turn.analysis.geometry_check',
  surface_intersection: 'turn.analysis.surface_intersection',
  fea_mesh: 'turn.analysis.fea_mesh',
  export_cad: 'turn.analysis.export_cad',
  planar_slice: 'turn.analysis.planar_slice',
  projection: 'turn.analysis.projection',
  degen_geom: 'turn.analysis.degen_geom',
  surface_patches: 'turn.analysis.surface_patches',
  degen_geom_mesh: 'turn.analysis.degen_geom_mesh',
  eminton_lord: 'turn.analysis.eminton_lord',
  planform: 'turn.analysis.planform',
  propeller: 'turn.analysis.propeller',
  airfoil: 'turn.analysis.airfoil',
}

const FS_WRITE_ACTION_KEYS: Record<string, I18nKey> = {
  write: 'turn.tool.fs_write.write',
  edit: 'turn.tool.fs_write.edit',
  mkdir: 'turn.tool.fs_write.mkdir',
  rename: 'turn.tool.fs_write.rename',
  delete: 'turn.tool.fs_write.delete',
  save_candidate: 'turn.tool.fs_write.save_candidate',
  open_model: 'turn.tool.fs_write.open_model',
  apply_live: 'turn.tool.fs_write.apply_live',
}

export function describeTool(
  tool: string,
  locale: Locale = 'en',
  args?: Record<string, unknown>,
): { title: string; category: string } {
  const hit = TOOL_KEYS[tool]
  const baseTitle = hit ? translate(hit.titleKey, undefined, locale) : tool
  const category = hit ? translate(hit.categoryKey, undefined, locale) : tool
  if (!args || Object.keys(args).length === 0) {
    return { title: baseTitle, category }
  }
  const shortPath = (raw: unknown): string => {
    if (typeof raw !== 'string' || !raw.trim()) return ''
    const trimmed = raw.trim()
    return trimmed.length > 42 ? `…${trimmed.slice(-40)}` : trimmed
  }
  if (tool === 'fs_read') {
    const p = shortPath(args.path)
    const pat = typeof args.pattern === 'string' && args.pattern.trim() ? ` (${args.pattern.trim().slice(0, 20)})` : ''
    return { title: p ? `${baseTitle} ${p}${pat}` : baseTitle, category }
  }
  if (tool === 'fs_write') {
    const act = typeof args.action === 'string' ? args.action : ''
    const p = shortPath(args.path || args.candidate_ref)
    const actionKey = FS_WRITE_ACTION_KEYS[act]
    const verb = actionKey ? translate(actionKey, undefined, locale) : baseTitle
    return { title: p ? `${verb} ${p}` : verb, category }
  }
  if (tool === 'run_python') {
    const scriptPath = shortPath(args.script_path)
    const label = typeof args.label === 'string' && args.label.trim() ? args.label.trim().slice(0, 32) : ''
    const rt = typeof args.runtime === 'string' ? args.runtime : ''
    const rtPrefix =
      rt === 'engineering'
        ? translate('turn.tool.run_python.engineering', undefined, locale)
        : rt === 'vsp'
          ? translate('turn.tool.run_python.vsp', undefined, locale)
          : baseTitle
    const suffix = scriptPath || label
    return { title: suffix ? `${rtPrefix} · ${suffix}` : rtPrefix, category }
  }
  return { title: baseTitle, category }
}

export function describeAnalyses(analyses: unknown, locale: Locale = 'en'): string[] {
  if (!Array.isArray(analyses)) return []
  return analyses
    .filter((a): a is string => typeof a === 'string' && a.trim().length > 0)
    .map((a) => {
      const key = ANALYSIS_KEYS[a.toLowerCase()]
      return key ? translate(key, undefined, locale) : a
    })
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
      imageRef?: string
      imageLabel?: string
      auditSummary?: { detached: number; asymmetric: number; overhangs: number }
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
  locale: Locale
}): ConversationTurn[] {
  const {
    events,
    reasoningSnapshots,
    partialStopTexts,
    toolProgressByCallId,
    optimisticAnswers,
    runActive,
    locale,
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
        const { title, category } = describeTool(tool, locale, args)
        const code = typeof args.code === 'string' && args.code.trim() ? args.code : undefined
        const analyses = tool === 'vsp_analyze' ? describeAnalyses(args.analyses, locale) : []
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
        const viewImg = asRecord(data.view_image)
        const reportObj = asRecord(data.report)
        const reportViews = Array.isArray(reportObj.views) ? reportObj.views.map(asRecord) : []
        const nestedOverlayRef = reportViews.find(
          (v) => typeof v.overlay_artifact_ref === 'string' && v.overlay_artifact_ref,
        )?.overlay_artifact_ref
        const overlayRef =
          typeof data.overlay_artifact_ref === 'string' && data.overlay_artifact_ref
            ? data.overlay_artifact_ref
            : typeof nestedOverlayRef === 'string' && nestedOverlayRef
              ? nestedOverlayRef
              : undefined
        const imageRef = ok
          ? (typeof viewImg.artifact_ref === 'string' && viewImg.artifact_ref
              ? viewImg.artifact_ref
              : overlayRef)
          : undefined
        const modelIdent = asRecord(data.model_identity)
        const imageLabel = imageRef
          ? String(modelIdent.label ?? viewImg.name ?? (overlayRef ? 'visual_diff.png' : '4-view render'))
          : undefined
        const geomAudit = asRecord(data.geometry_audit)
        const auditSummary =
          imageRef && Object.keys(geomAudit).length > 0
            ? {
                detached: Array.isArray(geomAudit.detached_parts) ? geomAudit.detached_parts.length : 0,
                asymmetric: Array.isArray(geomAudit.asymmetry_warnings) ? geomAudit.asymmetry_warnings.length : 0,
                overhangs: Array.isArray(geomAudit.envelope_overhangs) ? geomAudit.envelope_overhangs.length : 0,
              }
            : undefined
        if (step) {
          step.status = status
          step.durationMs = durationMs
          step.summary = summary
          step.error = error
          if (imageRef) {
            step.imageRef = imageRef
            step.imageLabel = imageLabel
            step.auditSummary = auditSummary
          }
        } else {
          const { title, category } = describeTool(tool || 'tool', locale)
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
            imageRef,
            imageLabel,
            auditSummary,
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
      } else if (ev.type === 'checkpoint' && p.kind === 'context_compacted') {
        const beforeMsgs = typeof p.before_messages === 'number' ? p.before_messages : 0
        const beforeTok = typeof p.before_tokens_est === 'number' ? p.before_tokens_est : 0
        const afterTok = typeof p.after_tokens_est === 'number' ? p.after_tokens_est : 0
        const durationMs = typeof p.duration_ms === 'number' ? p.duration_ms : null
        const preview = typeof p.summary_preview === 'string' ? p.summary_preview.trim() : ''
        const fmtK = (n: number) => (n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n))
        const statsText =
          beforeTok > 0 && afterTok > 0
            ? translate(
                'turn.compaction.stats',
                {
                  count: beforeMsgs,
                  before: fmtK(beforeTok),
                  after: fmtK(afterTok),
                },
                locale,
              )
            : translate('turn.compaction.archived', { count: beforeMsgs }, locale)
        processSteps.push({
          kind: 'tool',
          id: `checkpoint:${ev.seq}`,
          callId: `checkpoint:${ev.seq}`,
          seq: ev.seq,
          tool: 'context_compaction',
          title: translate('turn.tool.context_compaction', undefined, locale),
          category: translate('turn.cat.context', undefined, locale),
          args: {},
          analyses: [],
          status: 'ok',
          startedAt: Date.parse(ev.created_at) || Date.now(),
          durationMs,
          summary: preview ? `${statsText}\n${preview}` : statsText,
        })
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
