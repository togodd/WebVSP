import assert from 'node:assert/strict'
import test from 'node:test'
import { auditCoverage, collectOperationalAudit } from './agent-audit-evidence.mjs'

function fixture() {
  const events = ['a', 'b'].map(call_id => ({ type: 'tool_call', payload: { call_id } }))
  const items = []
  const row = (kind, metadata) => items.push({ seq: items.length + 1, kind, metadata })
  const a = { call_id: 'a', attempt_id: 'a1', tool: 'inspect' }
  const b = { call_id: 'b', attempt_id: 'b1', tool: 'inspect' }
  row('model_started', { invocation_id: 'm' })
  row('model_finished', { invocation_id: 'm' })
  row('tool_entered', a)
  row('registry_entered', a)
  row('browser_started', { ...a, rpc_id: 'rpc' })
  row('tool_entered', b)
  row('registry_entered', b)
  row('browser_finished', { ...a, rpc_id: 'rpc' })
  row('registry_returned', a)
  row('tool_returned', a)
  row('registry_returned', b)
  row('tool_returned', b)
  return { trace: { events }, audit: { recorded: true, items } }
}

test('accepts interleaved attempts and distinguishes logical calls from retries', () => {
  const { trace, audit } = fixture()
  const repeated = audit.items.filter(row => row.metadata.attempt_id === 'b1')
  for (const row of repeated) audit.items.push({ ...row, seq: audit.items.length + 1,
    metadata: { ...row.metadata, attempt_id: 'b2' } })
  const result = auditCoverage(trace, audit)
  assert.deepEqual(result.issues, [])
  assert.equal(result.registryCalls, 2)
  assert.equal(result.registryAttempts, 3)
})

test('rejects a paired RPC assigned to the wrong tool attempt', () => {
  const { trace, audit } = fixture()
  for (const item of audit.items.filter(row => row.kind.startsWith('browser_'))) {
    item.metadata = { ...item.metadata, call_id: 'b', attempt_id: 'b1' }
  }
  assert.ok(auditCoverage(trace, audit).issues.includes('browser-outside-registry:rpc'))
})

test('rejects orphan terminals, duplicate IDs, and review-rejected dispatch', () => {
  const { trace, audit } = fixture()
  trace.events.push({ type: 'approval_decided', payload: { call_id: 'b', approved: false } })
  audit.items.push({ seq: 13, kind: 'tool_returned', metadata: { attempt_id: 'never-started' } })
  audit.items.push({ seq: 14, kind: 'model_started', metadata: { invocation_id: 'm' } })
  const { issues } = auditCoverage(trace, audit)
  for (const issue of ['rejected-dispatch:b', 'no-tool_entered:never-started', 'duplicate-model_started:m']) {
    assert.ok(issues.includes(issue), issue)
  }
})

test('detects a registry entry without a return but allows an actual tool exception', () => {
  const { trace, audit } = fixture()
  audit.items = audit.items.filter(row => !(row.kind === 'registry_returned' && row.metadata.call_id === 'b'))
  assert.ok(auditCoverage(trace, audit).issues.includes('no-registry_returned:b1'))
  audit.items.at(-1).kind = 'tool_raised'
  assert.deepEqual(auditCoverage(trace, audit).issues, [])
})

test('detects a missing successful dispatch even if its whole interval was removed', () => {
  const { trace, audit } = fixture()
  trace.events.push({ type: 'tool_result', payload: { call_id: 'b', ok: true, duration_ms: 0 } })
  audit.items = audit.items.filter(row => row.metadata.call_id !== 'b')
  assert.ok(auditCoverage(trace, audit).issues.includes('successful-receipt-without-dispatch:b'))
})

test('rejects a stalled audit cursor without issuing another query', async () => {
  let calls = 0
  const api = async () => {
    calls++
    return { run_id: 'run', schema_version: 1, recorded: true, items: [], next_after: 0 }
  }
  await assert.rejects(collectOperationalAudit(api, 'run'), /cursor must advance/)
  assert.equal(calls, 1)
})
