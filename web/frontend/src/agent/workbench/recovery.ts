import { AgentHttpError } from '../httpClient'
import { record } from './analysisViews'
import type { ReplyPart } from './transcript'

type Localize = (chinese: string, english: string) => string

export type Recovery = {
  title: string
  message: string
  suggestion?: string
  action: 'vlm' | 'retry' | 'provider' | 'reconnect' | 'standard' | 'activity'
}

function convergenceHint(data: Record<string, unknown>) {
  const rows = [data, ...(Array.isArray(data.batch) ? data.batch.map(record) : [])]
  for (const row of rows) {
    const hint = record(row.convergence_hint ?? record(row.digest).convergence_hint)
    if (Object.keys(hint).length) return hint
  }
  return undefined
}

function classified(payload: Record<string, unknown>, l: Localize): Recovery | undefined {
  const data = record(payload.data)
  const detail = record(payload.detail)
  const code = String(data.code ?? detail.code ?? payload.code ?? '')
  const status = Number(data.provider_http_status ?? detail.provider_http_status ?? payload.provider_http_status ?? payload.status)
  const text = [payload.error, payload.message, payload.reason, data.message, detail.message].filter(value => typeof value === 'string').join(' ')

  if (data.effect_state === 'unknown' || code === 'OUTCOME_UNKNOWN') return {
    title: l('操作结果待确认', 'Operation outcome is uncertain'),
    message: l('先查原始标签页或操作回执，再决定是否重试。', 'Check the original tab or operation receipt before retrying.'),
    action: 'activity',
  }
  if (code === 'ISOLATED_INTERRUPTED') return {
    title: l('浏览器断开，隔离作业已中断', 'Browser disconnected during isolated work'),
    message: l('已完成的制品仍可回读。重新连接 WebVSP 后，继续会话以重跑未完成的作业。',
      'Completed artifacts remain available. Reconnect WebVSP, then resume the conversation to rerun the unfinished job.'),
    action: 'reconnect',
  }
  if (code === 'HOST_OFFLINE' || /\bHOST_OFFLINE\b/.test(text)) return {
    title: l('浏览器引擎已断开', 'Browser engine disconnected'),
    message: l('保持目标 WebVSP 标签页打开，并重新连接其中的引擎。', 'Keep the target WebVSP tab open and reconnect its engine.'),
    action: 'reconnect',
  }
  if (['STALE_MODEL', 'STALE_BASE', 'FROZEN_SNAPSHOT'].includes(code) || /\b(?:STALE_MODEL|STALE_BASE|FROZEN_SNAPSHOT)\b/.test(text)) return {
    title: l('需要重新读取模型', 'Model reference needs a fresh read'),
    message: l('当前几何已变化，或当前操作需要读取冻结候选。', 'The live geometry changed, or the operation needs a read of the frozen candidate.'),
    suggestion: l(
      '先重新读取当前模型和部件 ID；如果目标是已冻结的候选，按候选引用读取。核对来源和参数后再继续。',
      'Read the current model and part IDs again. If the target is a frozen candidate, inspect it by candidate reference. Verify the source and parameters before continuing.',
    ),
    action: 'retry',
  }
  if (code === 'TASK_NOT_ACTIVE' || /\bTASK_NOT_ACTIVE\b/.test(text)) return {
    title: l('任务状态已停止', 'Task is no longer active'),
    message: l('发送一条新指令，或开启新会话。', 'Send a new instruction or start a new thread.'),
    suggestion: l('重新开始任务，先核对当前模型与已保存的回执。', 'Start the task again and check the current model and saved receipts first.'),
    action: 'retry',
  }
  if (['TASK_BUDGET', 'TOOL_BUDGET'].includes(code) || /\b(?:TASK_BUDGET|TOOL_BUDGET)\b/.test(text)) return {
    title: l('本轮任务预算已用完', 'Task budget exhausted'),
    message: l('保留已验证结果，缩小剩余分析范围；继续求解前核对可用预算。', 'Keep verified results, narrow the remaining analysis, and check the available budget before solving again.'),
    suggestion: l('保留已有证据，只完成最必要的一项分析。先核对剩余预算；如需增加预算，请说明理由并请求确认。',
      'Keep the existing evidence and finish only the most important analysis. Check the remaining budget first and request approval if an increase is needed.'),
    action: 'standard',
  }
  if (status === 402 || ['402', 'HTTP_402', 'PROVIDER_PAYMENT_REQUIRED'].includes(code) || /\bHTTP[ :]+402\b/i.test(text)) return {
    title: l('模型账户需要充值或续订', 'Model account requires payment'),
    message: l('在模型设置中确认当前连接，再到服务商检查余额或套餐。', 'Confirm the connection in Provider settings, then check your provider balance or plan.'),
    action: 'provider',
  }
  if (status === 429 || ['429', 'HTTP_429', 'PROVIDER_RATE_LIMITED'].includes(code) || /\bHTTP[ :]+429\b/i.test(text)) return {
    title: l('模型请求受频率限制', 'Model rate limit reached'),
    message: l('稍后重试，或在模型设置中核对服务商的配额。', 'Try again later or check the provider quota in settings.'),
    action: 'provider',
  }
  if (['PROVIDER_TIMEOUT', 'PROVIDER_CONNECTION_FAILED', 'PROVIDER_TEST_FAILED'].includes(code)
      || /\b(?:proxy|TLS|SSL|certificate)\b|(?:ECONNRESET|ETIMEDOUT)/i.test(text)) return {
    title: l('无法连接模型服务', 'Model connection failed'),
    message: l('在模型设置里测试连接。若持续超时，检查代理、网络和 TLS 证书。', 'Test the connection in Provider settings. If it keeps timing out, check the proxy, network and TLS certificates.'),
    action: 'provider',
  }
  if (['WASM_OOM', 'OUT_OF_MEMORY'].includes(code) || /\bout of memory\b|\bOOM\b|cannot (?:enlarge|grow).*memory|memory.*allocation failed/i.test(text)) return {
    title: l('浏览器求解内存不足', 'Browser solver ran out of memory'),
    message: l('减少同时求解的分析项，或经确认降低网格密度。', 'Run fewer analyses together or confirm a lower mesh density.'),
    suggestion: l('把分析拆成单项顺序运行。先报告网格规模与精度要求；如果内存仍不足，请提出更粗网格并等待确认。',
      'Run the analyses one at a time. Report the mesh size and accuracy requirements first. If memory is still insufficient, propose a coarser mesh and ask for confirmation.'),
    action: 'retry',
  }
  return undefined
}

export function recoveryFromRequest(error: unknown, l: Localize): Recovery | undefined {
  return error instanceof AgentHttpError
    ? classified({ status: error.status, detail: error.detail, message: error.message }, l)
    : undefined
}

export function recoveryFromParts(parts: ReplyPart[], l: Localize): Recovery | undefined {
  for (const part of [...parts].reverse()) {
    if (part.kind === 'tool' && part.result) {
      const payload = part.result.payload
      const data = record(payload.data)
      if (data.code === 'CANCELLED') continue
      if (payload.ok === false) {
        return classified(payload, l) ?? {
          title: l('工程工具执行失败', 'Engineering tool failed'),
          message: l('请在活动记录中核对失败环节和工具参数。', 'Check the failed step and its arguments in Activity.'),
          suggestion: l('先核对失败的工具参数与已有回执，再从最近一次已验证的状态继续。', 'Check the failed tool arguments and existing receipts, then continue from the last verified state.'),
          action: 'retry',
        }
      }
      const hint = convergenceHint(data)
      if (hint) return {
        title: hint.status === 'invalid_nonphysical' ? l('气动结果未通过物理核查', 'Aerodynamic evidence rejected')
          : l('未达标准收敛', 'Standard convergence not reached'),
        message: l('请先检查几何集合和原生残差，再决定是否重算。', 'Check the geometry sets and native residuals before deciding whether to rerun.'),
        suggestion: l('若当前任务允许 VLM，请使用同一冻结模型与同一工况，核对薄面集合后重算并报告残差。',
          'If VLM is appropriate for this task, use the same frozen model and conditions. Verify the thin-surface set before rerunning and report the residuals.'),
        action: 'vlm',
      }
    }
    if (part.kind === 'event') {
      const { type, payload } = part.event
      if (type === 'run_state' || type === 'task_suspended') {
        const recovery = classified(payload, l)
        if (recovery) return recovery
      } else if (type === 'error') return classified(payload, l) ?? {
        title: l('本轮执行已中断', 'Run interrupted'),
        message: l('请查看活动记录中的失败原因和已完成的步骤。', 'Check Activity for the failure and the steps that completed.'),
        suggestion: l('以最近一次已验证的候选和原始约束为起点继续。', 'Continue from the last verified candidate and retain the original constraints.'),
        action: 'retry',
      }
    }
  }
  return undefined
}
