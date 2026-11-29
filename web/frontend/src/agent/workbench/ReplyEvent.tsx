import { type A3Event, type A3Question, type A3Task } from './api3'
import { MarkdownMessage } from './MarkdownMessage'
import { fmtArgs } from './presentation'
import { QuestionCarousel } from './QuestionCarousel'
import { TaskProgress } from './TaskProgress'
import { CandidateApproval } from './CandidateApproval'
import type { AgentThreadController } from './useAgentThread'
export function ReplyEvent({
  event,
  controller,
}: {
  event: A3Event
  controller: AgentThreadController
}) {
  const {
    l,
    events,
    setEvents,
    answeredQuestions,
    busy,
    decided,
    resumeRun,
    stopRunWithMode,
    answerQuestions,
    decide,
    questionGroup,
  } = controller
  const eventSeq = event.seq
  const payload = event.payload as {
    content?: string
    task?: A3Task
    text?: string
    steps?: string[]
    approval_id: string
    tool?: string
    args?: Record<string, unknown>
    scope?: 'once' | 'thread' | 'project'
    expired?: boolean
    approved?: boolean
    warnings?: unknown[]
    message?: string
    status?: string
  }
  if (event.type === 'assistant_message')
    return <MarkdownMessage content={String(payload.content ?? '')} />
  if (event.type === 'task_progress') {
    const nextTask = payload.task as A3Task | undefined
    return nextTask ? (
      <TaskProgress
        task={nextTask}
        l={l}
        onPause={() => void stopRunWithMode('pause')}
        onResume={() => void resumeRun()}
        onStop={() => void stopRunWithMode('stop')}
      />
    ) : null
  }
  if (event.type === 'question_requested') {
    const question = payload as unknown as A3Question
    if (!question.question_id || !Array.isArray(question.options)) return null
    const group = questionGroup(event)
    // One carousel per paused turn, anchored at its first question.
    if (group.length > 1 && group[0].question_id !== question.question_id)
      return null
    if (
      event.run_id &&
      events.some(
        (item) =>
          item.run_id === event.run_id &&
          item.type === 'run_state' &&
          item.payload.status === 'cancelled',
      )
    ) {
      return (
        <div className="wb-note">
          {question.question} ·{' '}
          {l('任务已停止，问题已过期', 'Run stopped; question expired')}
        </div>
      )
    }
    // Answered? Replace the whole card with one readable line per choice.
    const answeredAll = group.every(
      (item) => answeredQuestions[item.question_id],
    )
    if (answeredAll) {
      return (
        <div className="wb-answer-note" data-testid="wb-answer-note">
          {group.map((item) => {
            const answer = answeredQuestions[item.question_id]
            const picked = (answer.selected ?? []).map(
              (id) =>
                item.options.find((option) => option.id === id)?.label ?? id,
            )
            if (answer.custom) picked.push(answer.custom)
            return (
              <p key={item.question_id}>
                <span>{item.question}</span>
                {l('已选择：', 'Selected: ')}
                {picked.filter(Boolean).join(l('、', ', ')) ||
                  l('（跳过）', '(skipped)')}
              </p>
            )
          })}
        </div>
      )
    }
    return (
      <QuestionCarousel
        questions={group}
        answered={answeredQuestions}
        l={l}
        busy={busy}
        onSubmit={answerQuestions}
      />
    )
  }
  if (event.type === 'reasoning')
    return (
      <details className="wb-reasoning">
        <summary className="wb-inline-summary">
          <span className="wb-disclosure" aria-hidden="true" />
          {l('思考过程', 'Reasoning')}
        </summary>
        <div className="wb-tool-body wb-reasoning-text">{payload.text}</div>
      </details>
    )
  if (event.type === 'plan')
    return (
      <details className="wb-plan">
        <summary className="wb-inline-summary">
          <span className="wb-disclosure" aria-hidden="true" />
          {l('计划', 'Plan')}
        </summary>
        <div className="wb-tool-body">
          <ol>
            {(payload.steps ?? []).map((step: string, index: number) => (
              <li key={index}>{step}</li>
            ))}
          </ol>
        </div>
      </details>
    )
  if (event.type === 'approval_requested') {
    if (decided.has(payload.approval_id))
      return (
        <details className="wb-reasoning">
          <summary className="wb-inline-summary">
            <span className="wb-disclosure" aria-hidden="true" />
            {l('审批', 'Approval')} · {payload.tool}
          </summary>
          <div className="wb-tool-body">{fmtArgs(payload.args ?? {})}</div>
        </details>
      )
    return (
      <div className="wb-approval" data-testid="wb-approval">
        <div>
          <b>{l('需要确认', 'Approval')}</b>
          <span> {payload.tool}</span>
          <p className="wb-note">{fmtArgs(payload.args ?? {})}</p>
          {controller.projectId && ['design_candidate_apply', 'vsp_apply'].includes(payload.tool ?? '') && typeof payload.args?.candidate_ref === 'string' &&
            <CandidateApproval projectId={controller.projectId} candidateRef={payload.args.candidate_ref} />}
        </div>
        <div className="wb-actions">
          <select
            className="wb-scope"
            data-testid="wb-scope"
            value={String(payload.scope ?? 'once')}
            onChange={(event) => {
              const next = event.target.value
              setEvents((current) =>
                current.map((item) =>
                  item.seq === eventSeq
                    ? { ...item, payload: { ...item.payload, scope: next } }
                    : item,
                ),
              )
            }}
          >
            <option value="once">{l('仅这一次', 'Once')}</option>
            <option value="thread">{l('本线程记住', 'This thread')}</option>
            <option value="project">{l('本项目记住', 'This project')}</option>
          </select>
          <button
            className="wb-primary"
            disabled={busy}
            onClick={() =>
              void decide(
                payload.approval_id,
                true,
                (payload.scope as 'once' | 'thread' | 'project') ?? 'once',
              )
            }
          >
            {l('允许', 'Allow')}
          </button>
          <button
            className="wb-ghost"
            disabled={busy}
            onClick={() => void decide(payload.approval_id, false)}
          >
            {l('拒绝', 'Deny')}
          </button>
        </div>
      </div>
    )
  }
  if (event.type === 'approval_decided')
    return (
      <div key={event.seq} className="wb-note">
        {l('审批', 'Approval')}：
        {payload.expired
          ? l('已过期', 'expired')
          : payload.approved
            ? l('已允许', 'allowed')
            : l('已拒绝', 'denied')}
      </div>
    )
  if (event.type === 'verification_warning') {
    const warnings = Array.isArray(payload.warnings)
      ? payload.warnings.map(String).filter(Boolean)
      : []
    return warnings.length ? (
      <div key={event.seq} className="wb-note wb-warning">
        {l('验证提示：', 'Verification warning: ')}
        {warnings.join(l('；', '; '))}
      </div>
    ) : null
  }
  if (event.type === 'error')
    return (
      <div key={event.seq} className="wb-error">
        {payload.message}
      </div>
    )
  if (event.type === 'run_state' && payload.status === 'cancelled')
    return (
      <div key={event.seq} className="wb-note">
        {l(
          '本轮已停止，已完成的记录保留。',
          'Stopped; finished records are kept.',
        )}
      </div>
    )
  return null
}
