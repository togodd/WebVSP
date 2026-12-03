/** Wire vocabulary shared by live subscriptions and durable event replay. */
export const AGENT_EVENT_TYPES = [
  'user_message', 'assistant_message', 'reasoning', 'plan',
  'tool_call', 'tool_result', 'approval_requested', 'approval_decided',
  'artifact', 'checkpoint', 'error', 'run_state', 'task_progress',
  'question_requested', 'question_answered', 'checkpoint_saved', 'waiting_browser', 'task_suspended',
  'verification_warning', 'tool_progress',
  'memory_proposed', 'model_step',
] as const

/** Live-only SSE frames have no durable sequence number. */
export const EPHEMERAL_SSE_EVENTS = [
  'assistant_delta', 'reasoning_delta', 'stream_reset',
] as const

export type EphemeralSseEvent = typeof EPHEMERAL_SSE_EVENTS[number]
