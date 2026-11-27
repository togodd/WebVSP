import { useState } from 'react'
import type { A3Question, A3QuestionAnswer } from './api3'

type Copy = (cn: string, en: string) => string

export function InlineChoice({ question, l, answered, onAnswer }: {
  question: A3Question
  l: Copy
  answered?: A3QuestionAnswer
  onAnswer: (answer: A3QuestionAnswer) => Promise<void> | void
}) {
  const [selected, setSelected] = useState<string[]>(answered?.selected ?? [])
  const [custom, setCustom] = useState(answered?.custom ?? '')
  const [submitting, setSubmitting] = useState(false)
  const done = answered != null
  const submit = async (answer: A3QuestionAnswer = { selected, custom: custom.trim() || undefined }) => {
    if (submitting || done || (question.required && answer.selected.length === 0 && !answer.custom?.trim())) return
    setSubmitting(true)
    try { await onAnswer(answer) } finally { setSubmitting(false) }
  }
  return <section className={`wb-choice${done ? ' is-answered' : ''}`} data-testid={`inline-choice-${question.question_id}`} aria-label={question.question}>
    <div className="wb-choice-question"><b>{question.question}</b>{done && <span className="wb-choice-recorded">{l('已记录', 'Recorded')}</span>}</div>
    <div className="wb-choice-options" role="group" aria-label={l('选项', 'Options')}>
      {question.options.slice(0, 3).map(option => <label key={option.id} className={`wb-choice-option${selected.includes(option.id) ? ' is-selected' : ''}`}>
        <input type={question.multi_select ? 'checkbox' : 'radio'} name={`choice-${question.question_id}`} value={option.id} checked={selected.includes(option.id)} disabled={done || submitting}
          onChange={() => setSelected(values => question.multi_select ? (values.includes(option.id) ? values.filter(value => value !== option.id) : [...values, option.id]) : [option.id])} />
        <span><b>{option.label}</b>{option.description && <small>{option.description}</small>}</span>
      </label>)}
    </div>
    {question.allow_custom && <textarea className="wb-choice-custom" value={custom} disabled={done || submitting} onChange={event => setCustom(event.target.value)} placeholder={l('补充说明（可选）', 'Add context (optional)')} aria-label={l('自定义回答', 'Custom answer')} />}
    <div className="wb-choice-actions">
      {!question.required && <button type="button" className="wb-ghost" disabled={done || submitting} onClick={() => void submit({ selected: [] })}>{l('跳过', 'Skip')}</button>}
      <button type="button" className="wb-primary" disabled={done || submitting || (question.required && selected.length === 0 && !custom.trim())} onClick={() => void submit()}>{submitting ? l('提交中…', 'Submitting…') : done ? l('已提交', 'Submitted') : l('提交', 'Submit')}</button>
    </div>
  </section>
}
