/** Wire vocabulary shared by live subscriptions and durable event replay. */
export const AGENT_EVENT_TYPES = [
  'user_message', 'assistant_message', 'reasoning', 'plan',
  'tool_call', 'tool_result', 'approval_requested', 'approval_decided',
  'artifact', 'checkpoint', 'error', 'run_state', 'task_progress',
  'question_requested', 'question_answered', 'checkpoint_saved', 'waiting_browser', 'task_suspended',
  'verification_warning', 'tool_progress',
  'memory_proposed', 'model_step',
] as const
