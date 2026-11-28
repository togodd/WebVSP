// Read the operational stream alongside (not instead of) the conversation and oracle.
import assert from 'node:assert/strict'

export async function collectOperationalAudit(api, runId, { required = false } = {}) {
  const items = []
  let after = 0
  for (let page = 0; page < 150; page++) {
    const result = await api(`/api/agent3/runs/${runId}/audit?after=${after}&limit=17`)
    assert.equal(result.run_id, runId)
    assert.equal(result.schema_version, 1)
    if (!result.recorded) {
      assert.ok(!required, 'Operational audit is not recorded for this disposable run')
      return { recorded: false, items }
    }
    const initial = after
    assert.ok(Array.isArray(result.items), 'Operational audit must contain an item array')
    for (const item of result.items) {
      assert.ok(Number.isSafeInteger(item.seq) && item.seq > after, 'Operational audit must be strictly ordered and paginated')
      after = item.seq
      items.push(item)
    }
    if (result.next_after === null) return { recorded: true, items }
    assert.ok(after > initial && result.next_after === after, 'Operational audit cursor must advance')
  }
  throw new Error('Operational audit exceeded the test pagination budget')
}

export function auditCoverage(trace, audit) {
  if (!audit.recorded) return { recorded: false }
  const issues = []
  const rows = new Map()
  let previous = 0
  for (const item of audit.items) {
    if (!Number.isSafeInteger(item.seq) || item.seq <= previous) issues.push(`audit-sequence:${item.seq}`)
    previous = item.seq
    if (!rows.has(item.kind)) rows.set(item.kind, [])
    rows.get(item.kind).push(item)
  }
  function index(kinds, field) {
    const result = new Map()
    for (const kind of kinds) for (const row of rows.get(kind) ?? []) {
      const id = row.metadata?.[field]
      if (typeof id !== 'string' || !id) issues.push(`missing-${field}:${row.seq}`)
      else if (result.has(id)) issues.push(`duplicate-${kind}:${id}`)
      else result.set(id, row)
    }
    return result
  }
  function pairs(start, ends, field, same = () => true, allowOpen = () => false) {
    const starts = index([start], field), finishes = index(ends, field)
    for (const [id, row] of starts) {
      const finish = finishes.get(id)
      if (!finish && !allowOpen(id)) issues.push(`no-${ends[0]}:${id}`)
      if (finish && (row.seq >= finish.seq || !same(row.metadata, finish.metadata))) issues.push(`invalid-pair-${start}:${id}`)
    }
    for (const id of finishes.keys()) if (!starts.has(id)) issues.push(`no-${start}:${id}`)
    return { starts, finishes }
  }
  const sameAttempt = (a, b) => ['call_id', 'tool', 'attempt_id'].every(key => a[key] === b[key])
  const model = pairs('model_started', ['model_finished'], 'invocation_id')
  const tool = pairs('tool_entered', ['tool_returned', 'tool_raised'], 'attempt_id', sameAttempt)
  const browser = pairs('browser_started', ['browser_finished'], 'rpc_id', sameAttempt)
  const registry = pairs('registry_entered', ['registry_returned'], 'attempt_id', sameAttempt,
    id => tool.finishes.get(id)?.kind === 'tool_raised')
  const proposals = new Set(trace.events.filter(event => event.type === 'tool_call').map(event => event.payload.call_id))
  if (proposals.size && model.starts.size === 0) issues.push('missing-model-invocations')
  const rejected = new Set(trace.events.filter(event => event.type === 'approval_decided' && event.payload.approved === false)
    .map(event => event.payload.call_id).filter(Boolean))
  const within = (row, start, end) => !!start && !!end && start.seq < row.seq && row.seq < end.seq &&
    sameAttempt(start.metadata, row.metadata)
  const dispatched = new Set()
  for (const [id, row] of registry.starts) {
    const call = row.metadata.call_id
    if (!proposals.has(call)) issues.push(`unknown-dispatch:${call}`)
    if (rejected.has(call)) issues.push(`rejected-dispatch:${call}`)
    if (!within(row, tool.starts.get(id), tool.finishes.get(id)) ||
        (registry.finishes.has(id) && !within(registry.finishes.get(id), tool.starts.get(id), tool.finishes.get(id)))) {
      issues.push(`registry-outside-tool-attempt:${id}`)
    }
    if (call) dispatched.add(call)
  }
  for (const [id, start] of browser.starts) {
    const attempt = start.metadata.attempt_id
    const dispatch = registry.starts.get(attempt)
    const end = registry.finishes.get(attempt) ?? tool.finishes.get(attempt)
    const finish = browser.finishes.get(id)
    if (!within(start, dispatch, end) || (finish && !within(finish, dispatch, end))) issues.push(`browser-outside-registry:${id}`)
  }
  for (const row of rows.get('dispatch_blocked') ?? []) {
    const attempt = row.metadata?.attempt_id
    if (!within(row, tool.starts.get(attempt), tool.finishes.get(attempt)) || registry.starts.has(attempt)) {
      issues.push(`blocked-dispatch-conflict:${attempt}`)
    }
  }
  // Successful Registry receipts include a duration from the adapter artifact.
  // Native middleware results and synthetic approval decisions need not dispatch.
  for (const { type, payload } of trace.events) {
    if (type === 'tool_result' && payload.ok === true && Number.isFinite(payload.duration_ms) &&
        !dispatched.has(payload.call_id)) issues.push(`successful-receipt-without-dispatch:${payload.call_id}`)
  }
  return { recorded: true, issues, rows: audit.items.length, modelInvocations: model.starts.size,
    browserCalls: browser.starts.size, toolAttempts: tool.starts.size, registryCalls: dispatched.size,
    registryAttempts: registry.starts.size }
}
