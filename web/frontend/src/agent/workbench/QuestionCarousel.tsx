import { useEffect, useState } from 'react'
import { CadIcon } from '../../components/CadIcon'
import type { A3Question, A3QuestionAnswer } from './api3'

type Copy = (cn: string, en: string) => string

const filled = (answer?: A3QuestionAnswer) =>
  Boolean(answer && (answer.selected.length > 0 || answer.custom?.trim()))

/**
 * Several questions from one paused turn are one interaction: show a single card
 * with side-by-side paging, keep every draft, then submit them together. The
 * Agent resumes on the server only once the whole batch is answered.
 */
export function QuestionCarousel({ questions, answered, l, busy, onSubmit }: {
  questions: A3Question[]
  answered: Record<string, A3QuestionAnswer>
  l: Copy
  busy?: boolean
  onSubmit: (answers: Array<{ question: A3Question; answer: A3QuestionAnswer }>) => Promise<void> | void
}) {
  const [index, setIndex] = useState(0)
  const [drafts, setDrafts] = useState<Record<string, A3QuestionAnswer>>(() => {
    const initial: Record<string, A3QuestionAnswer> = {}
    for (const question of questions) if (answered[question.question_id]) initial[question.question_id] = answered[question.question_id]
    return initial
  })
  const [submitting, setSubmitting] = useState(false)
  const [failure, setFailure] = useState('')

  useEffect(() => {
    setDrafts(current => {
      const next = { ...current }
      for (const question of questions) if (answered[question.question_id]) next[question.question_id] = answered[question.question_id]
      return next
    })
  }, [questions, answered])

  const current = questions[Math.min(index, questions.length - 1)]
  if (!current) return null
  const total = questions.length
  const done = questions.filter(question => answered[question.question_id]).length
  const readyCount = questions.filter(question => answered[question.question_id]
    || filled(drafts[question.question_id])
    || (!question.required && drafts[question.question_id] !== undefined)).length
  const outstanding = questions.filter(question => !answered[question.question_id]
    && question.required && !filled(drafts[question.question_id]))
  const complete = questions.every(question => answered[question.question_id])
  const draft = drafts[current.question_id] ?? { selected: [] }
  const recorded = answered[current.question_id] != null

  const write = (answer: A3QuestionAnswer) => setDrafts(values => ({ ...values, [current.question_id]: answer }))
  const label = (question: A3Question, position: number) =>
    `${position + 1}. ${question.question.length > 34 ? `${question.question.slice(0, 34)}…` : question.question}`

  const submit = async () => {
    if (submitting || busy || outstanding.length) return
    const batch = questions
      .filter(question => !answered[question.question_id])
      .map(question => ({
        question,
        answer: drafts[question.question_id] ?? { selected: [] },
      }))
    if (!batch.length) return
    setSubmitting(true)
    setFailure('')
    try { await onSubmit(batch) }
    catch (error) { setFailure(error instanceof Error ? error.message : String(error)) }
    finally { setSubmitting(false) }
  }

  return <section className="wb-choice wb-carousel" data-testid={`inline-choice-${current.question_id}`} aria-label={current.question}>
    <div className="wb-carousel-head">
      <b className="wb-carousel-title">{l('待确认问题', 'Questions')}</b>
      <span className="wb-carousel-count" data-testid="wb-carousel-count">
        {complete ? l(`已回答 ${done}/${total}`, `${done}/${total} answered`) : l(`已填写 ${readyCount}/${total}`, `${readyCount}/${total} ready`)}
      </span>
    </div>
    {total > 1 && <div className="wb-carousel-tabs" role="tablist" aria-label={l('问题切换', 'Questions')}>
      {questions.map((question, position) => {
        const state = answered[question.question_id] ? 'answered' : filled(drafts[question.question_id]) ? 'draft' : 'open'
        return <button key={question.question_id} type="button" role="tab" aria-selected={position === index}
          className={`wb-carousel-tab is-${state}${position === index ? ' is-current' : ''}`}
          data-testid={`wb-question-tab-${question.question_id}`}
          disabled={submitting || busy}
          onClick={() => setIndex(position)}>
          <span className="wb-carousel-tab-mark" aria-hidden="true">{state === 'answered' ? <CadIcon name="check" /> : state === 'draft' ? <CadIcon name="progress" /> : position + 1}</span>
          <span className="wb-carousel-tab-label">{label(question, position)}</span>
        </button>
      })}
    </div>}
    <div className="wb-carousel-card" role="tabpanel" aria-label={current.question}>
      <div className="wb-choice-question">
        <b>{current.question}</b>
        {current.unit && <span className="wb-carousel-optional">{l('单位', 'Unit')}: {current.unit}</span>}
        {recorded && <span className="wb-choice-recorded">{l('已记录', 'Recorded')}</span>}
        {!recorded && !current.required && <span className="wb-carousel-optional">{l('可选', 'Optional')}</span>}
      </div>
      <div className="wb-choice-options" role="group" aria-label={l('选项', 'Options')}>
        {current.options.slice(0, 3).map(option => <label key={option.id} className={`wb-choice-option${draft.selected.includes(option.id) ? ' is-selected' : ''}`}>
          <input type={current.multi_select ? 'checkbox' : 'radio'} name={`choice-${current.question_id}`} value={option.id}
            checked={draft.selected.includes(option.id)} disabled={recorded || submitting || busy}
            onChange={() => write({
              ...draft,
              selected: current.multi_select
                ? (draft.selected.includes(option.id) ? draft.selected.filter(value => value !== option.id) : [...draft.selected, option.id])
                : [option.id],
            })} />
          <span><b>{option.label}{option.recommended ? ` · ${l('推荐', 'Recommended')}` : ''}</b>{option.description && <small>{option.description}</small>}</span>
        </label>)}
      </div>
      {!recorded && current.options.some(option => option.recommended) && <button type="button" className="wb-link"
        disabled={submitting || busy} onClick={() => write({ ...draft, selected: current.options.filter(option => option.recommended).map(option => option.id) })}>
        {l('采用推荐值', 'Use recommended values')}
      </button>}
      {current.allow_custom && <textarea className="wb-choice-custom" value={draft.custom ?? ''} disabled={recorded || submitting || busy}
        onChange={event => write({ ...draft, custom: event.target.value })}
        placeholder={l('补充说明（可选）', 'Add context (optional)')} aria-label={l('自定义回答', 'Custom answer')} />}
    </div>
    <div className="wb-carousel-actions">
      {total > 1 ? <div className="wb-carousel-nav">
        <button type="button" className="wb-ghost" data-testid="wb-question-prev"
          disabled={index === 0 || submitting} onClick={() => setIndex(value => Math.max(0, value - 1))}>
          {l('上一题', 'Previous')}
        </button>
        <span className="wb-carousel-position">{l(`第 ${index + 1} / ${total} 题`, `Question ${index + 1} of ${total}`)}</span>
        <button type="button" className="wb-ghost" data-testid="wb-question-next"
          disabled={index >= total - 1 || submitting} onClick={() => setIndex(value => Math.min(total - 1, value + 1))}>
          {l('下一题', 'Next')}
        </button>
      </div> : <span />}
      {!complete && <button type="button" className="wb-primary" data-testid="wb-question-submit"
        disabled={submitting || busy || outstanding.length > 0}
        title={outstanding.length ? l(`还有 ${outstanding.length} 题必答`, `${outstanding.length} required left`) : undefined}
        onClick={() => void submit()}>
        {submitting ? l('提交中…', 'Submitting…') : outstanding.length
          ? l(`还需回答 ${outstanding.length} 题`, `${outstanding.length} left`)
          : l(`提交全部 ${total} 个回答`, `Submit all ${total}`)}
      </button>}
    </div>
    {failure && <div className="wb-carousel-error" role="alert">{failure}</div>}
  </section>
}
