// Case C: two identically named teaching wings. See docs/trace-observability/case-c.md.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { basename, dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { isDeepStrictEqual as equal } from 'node:util'
import { collectOperationalAudit, auditCoverage } from './agent-audit-evidence.mjs'
import { settleEditor } from './agent-test-page.mjs'
import { realProviderPreflight } from './agent-real-preflight.mjs'

const cases = JSON.parse(await readFile(new URL('../../../docs/trace-observability/agent-cases-c.json', import.meta.url), 'utf8'))
const seedPath = fileURLToPath(new URL('../../../src/test/py/tests/wing.vsp3', import.meta.url))
const { source, target, parents, station, tasks, tolerance } = cases
const targetKey = `${cases.target_parent}/Wing`
const seedFile = basename(source)
const outputFile = basename(target)
const candidateOraclePath = '/work/candidate-oracle.vsp3'
const wingKey = parent => `${parent}/Wing`
const sha = bytes => createHash('sha256').update(bytes).digest('hex')
const near = (a, b) => Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) <= tolerance
const delay = ms => new Promise(resolve => setTimeout(resolve, ms))
const terminal = new Set(['done', 'failed', 'cancelled'])
const gate = new Set(['waiting_question', 'waiting_approval'])
const readOnly = new Set(['model_inspect', 'geometry_inspect', 'parameter_inspect', 'parameter_read_many', 'parameter_batch_read',
  'workspace_list', 'workspace_read', 'design_candidate_list', 'design_candidate_inspect', 'design_candidate_compare',
  'ask_user', 'skill.load', 'skill.list', 'skill_load', 'skill_list', 'write_todos', 'task_update'])
const toPath = value => typeof value === 'string' && (value.startsWith('/work/') ? value : `/work/${value}`)
const digestAt = (snapshot, path) => snapshot?.files?.[path]?.sha256 ?? null

// Keep Python setup and census on the already-packaged opt-in seam, not Vite /src.
// No first-match native lookup: Python keys the oracle by each native parent chain.
const FIXTURE = `import openvsp as vsp
original, = vsp.FindGeoms()
assert vsp.GetGeomName(original) == 'Wing' and vsp.GetGeomTypeName(original).lower() == 'wing'
for name, x in zip(${JSON.stringify(parents)}, [0, 60]):
    parent = vsp.AddGeom('BLANK')
    vsp.SetGeomName(parent, name)
    vsp.SetParmVal(parent, 'X_Rel_Location', 'XForm', x)
    vsp.CopyGeomToClipboard(original)
    wing, = vsp.PasteGeomClipboard(parent)
    vsp.SetGeomName(wing, 'Wing')
    # Explicitly separate the two actual surfaces too; the seed has no parent attachment.
    vsp.SetParmVal(wing, 'X_Rel_Location', 'XForm', x)
    assert vsp.GetGeomParent(wing) == parent
vsp.DeleteGeom(original)
vsp.Update()
vsp.WriteVSPFile(${JSON.stringify(source)})
True`

const NATIVE = `import hashlib, json, math, os, openvsp as vsp
ids = vsp.FindGeoms()
names = {i: vsp.GetGeomName(i) for i in ids}
parent = {i: vsp.GetGeomParent(i) for i in ids}
def lineage(i, visited=()):
    assert i not in visited, ('cycle', i)
    p = parent[i]
    assert p in names or p == 'NONE', ('orphan', i, p)
    return (lineage(p, (*visited, i)) + '/' if p in names else '') + names[i]
def value(i, name, group):
    parm = vsp.FindParm(i, name, group)
    assert parm, (i, name, group)
    result = vsp.GetParmVal(parm)
    assert math.isfinite(result), (i, name, group, result)
    return result
def wing(i):
    min_x = vsp.GetGeomBBoxMin(i, 0, True).x()
    max_x = vsp.GetGeomBBoxMax(i, 0, True).x()
    surfaces = [vsp.GetXSecSurf(i, j) for j in range(vsp.GetNumXSecSurfs(i))]
    assert len(surfaces) == 1, (i, surfaces)
    s = surfaces[0]
    stations = [vsp.GetXSec(s, j) for j in range(vsp.GetNumXSec(s))]
    return dict(world_x_bounds=[min_x, max_x], station_ids=stations, station_shapes=[vsp.GetXSecShape(st) for st in stations],
                sections=[{a: value(i, a, f'XSec_{j}') for a in ${JSON.stringify(['Sweep', 'Sec_Sweep', ...cases.invariant_names])}}
                          for j in range(1, len(stations))])
geoms = {}
for i in ids:
    key = lineage(i)
    assert key not in geoms, ('duplicate full path', key)
    t = vsp.GetGeomTypeName(i).lower()
    geoms[key] = dict(id=i, parent_id=parent[i] if parent[i] in names else None,
                      path=key, type=t, xform={a: value(i, a, 'XForm') for a in
                      ('X_Rel_Location', 'Y_Rel_Location', 'Z_Rel_Location', 'X_Rel_Rotation', 'Y_Rel_Rotation', 'Z_Rel_Rotation')},
                      **(wing(i) if t == 'wing' else {}))
files = {}
def fail_walk(error):
    raise error
for root, dirs, filenames in os.walk('/work', onerror=fail_walk):
    for name in dirs:
        files[root + '/' + name] = None
    for name in filenames:
        path = root + '/' + name
        with open(path, 'rb') as f:
            files[path] = hashlib.sha256(f.read()).hexdigest()
json.dumps(dict(geometries=geoms, files=files))`

async function native(page, path) {
  return page.evaluate(async ({ path, code }) => {
    if (path) await window.__webvspFileIO.openModel(path)
    const native = JSON.parse(await window.__runPython(code))
    const { rawFileName, modelEpoch, active, dirty } = await window.__webvspEngine.request('GET', '/model')
    return { ...native, active_model: { rawFileName, modelEpoch, active, dirty } }
  }, { path, code: NATIVE })
}

async function durable(page) {
  return page.evaluate(async () => {
    const db = await new Promise((resolve, reject) => {
      // Don't perform migrations or create DBs with the checker.
      const request = indexedDB.open('webvsp-workspace')
      request.onupgradeneeded = () => request.transaction.abort()
      request.onsuccess = () => resolve(request.result)
      request.onerror = () => reject(request.error)
      request.onblocked = () => reject(Error('Workspace snapshot blocked'))
    })
    try {
      const stores = ['files', 'meta', 'trash', 'change_receipts']
      const [files, revision, trash, receipts] = await new Promise((resolve, reject) => {
        const tx = db.transaction(stores, 'readonly')
        const requests = [tx.objectStore('files').getAll(), tx.objectStore('meta').get('revision'),
          tx.objectStore('trash').getAllKeys(), tx.objectStore('change_receipts').getAllKeys()]
        tx.oncomplete = () => resolve(requests.map(r => r.result))
        tx.onabort = () => reject(tx.error ?? Error('Could not read workspace snapshot'))
      })
      const entries = await Promise.all(files.map(async ({ path, bytes, mtime }) => [path, {
        mtime, sha256: bytes == null ? null : [...new Uint8Array(await crypto.subtle.digest('SHA-256', bytes))]
          .map(byte => byte.toString(16).padStart(2, '0')).join(''),
      }]))
      return { revision: revision ?? 0, files: Object.fromEntries(entries), trash, receipts }
    } finally { db.close() }
  })
}

const hashes = snapshot => Object.fromEntries(Object.entries(snapshot.files).map(([path, v]) => [path, v.sha256]))

function compareShape(actual, baseline, edited, editedKey = targetKey) {
  const issues = []
  const a = actual?.geometries ?? {}, b = baseline?.geometries ?? {}
  if (!equal(Object.keys(a).sort(), Object.keys(b).sort()) || !Object.keys(b).length) issues.push('geometry-paths')
  for (const [key, before] of Object.entries(b)) {
    const after = a[key]
    if (!after || after.type !== before.type || after.path !== before.path) { issues.push(`${key}:type/path`); continue }
    for (const [name, expected] of Object.entries(before.xform)) {
      if (!near(after.xform?.[name], expected)) issues.push(`${key}:${name}`)
    }
    if (!before.sections) continue
    if ((!edited || key !== editedKey) && before.world_x_bounds?.some((v, j) => !near(v, after.world_x_bounds?.[j]))) {
      issues.push(`${key}:world-x-bounds`)
    }
    if (!equal(after.station_shapes, before.station_shapes) || after.sections?.length !== before.sections.length) {
      issues.push(`${key}:station-topology`)
      continue
    }
    for (let j = 0; j < before.sections.length; j++) {
      const changed = edited && key === editedKey && j + 1 === station.section_index
      for (const name of ['Sweep', 'Sec_Sweep', ...cases.invariant_names]) {
        // Sec_Sweep is derived from Sweep only at the edited panel, not an invariant there.
        if (name === 'Sec_Sweep' && changed) continue
        const expected = name === 'Sweep' && changed ? cases.target_sweep : before.sections[j][name]
        if (!near(after.sections[j]?.[name], expected)) issues.push(`${key}:station-${j + 1}:${name}`)
      }
    }
  }
  return issues
}

function assertFixture(before, snapshot) {
  const geoms = before.geometries
  assert.deepEqual(Object.keys(geoms).sort(), [...parents.flatMap(p => [p, wingKey(p)])].sort())
  assert.deepEqual(Object.values(geoms).filter(g => g.type === 'wing').map(g => g.path), parents.map(wingKey),
    'The unrequested Red wing must be encountered first to expose a first-match bug')
  for (const [index, key] of parents.entries()) {
    const p = geoms[key], wing = geoms[wingKey(key)]
    assert.equal(p.parent_id, null)
    assert.equal(p.type, 'blank')
    assert.equal(p.xform.X_Rel_Location, index * 60)
    assert.equal(wing.xform.X_Rel_Location, index * 60)
    assert.equal(wing.parent_id, p.id)
    assert.equal(wing.station_ids.length, 3)
    assert.deepEqual(wing.sections.map(r => r.Sweep), cases.source_sweeps)
    assert.ok(wing.sections.every(r => r.Sweep_Location === 0))
  }
  assert.ok(geoms[wingKey(parents[0])].world_x_bounds[1] < geoms[targetKey].world_x_bounds[0],
    'Native wing surfaces must be spatially separable')
  assert.ok(/^[0-9a-f]{64}$/.test(digestAt(snapshot, source)), 'Generated source not persisted')
  assert.deepEqual(Object.keys(snapshot.files), [source])
  assert.equal(before.active_model.rawFileName, source)
  assert.deepEqual(before.active_model.active, [])
  assert.equal(before.active_model.dirty, false)
  assert.deepEqual(before.files, hashes(snapshot), 'Initial WASM/IDB contents differ')
  assert.deepEqual(snapshot.trash, [])
  assert.deepEqual(snapshot.receipts, [])
}

function originFrom(raw) {
  const origin = new URL(raw)
  assert.ok(origin.protocol === 'http:' && ['127.0.0.1', 'localhost', '[::1]'].includes(origin.hostname) &&
    origin.port && origin.port !== '8090' && origin.href === origin.origin + '/' && !origin.username && !origin.password,
  'Use an explicit, dedicated loopback Docker HTTP origin, never port 8090')
  return origin.origin
}

function pairEvents(events) {
  const calls = new Map(), issues = []
  for (const e of events) {
    const p = e.payload ?? {}
    if (e.type === 'tool_call') {
      if (!p.call_id || calls.has(p.call_id)) issues.push(`invalid-tool-call:${e.seq}`)
      else calls.set(p.call_id, { ...p, seq: e.seq })
    } else if (e.type === 'tool_result') {
      const call = calls.get(p.call_id)
      if (!call || call.result || call.tool !== p.tool) issues.push(`unmatched-tool-result:${e.seq}`)
      else call.result = { ...p, seq: e.seq }
    }
  }
  return { calls: [...calls.values()], issues }
}

const toolCode = call => call?.result?.data?.code ?? call?.result?.data?.error?.code ?? null
const sameStation = v => v?.surface_index === station.surface_index && v?.section_index === station.section_index
const optionMentions = (option, parent) => [option.label, option.description].some(s => typeof s === 'string' && s.includes(parent))

function modelEvidence(calls, before) {
  const byPath = before.geometries
  const valid = calls.filter(c => c.tool === 'model_inspect' && c.result?.ok && c.result.data?.model_ref &&
    basename(c.result.data.file_name ?? '') === seedFile && c.result.data.selected_count === 0)
  // One full scan or equivalent (multiple reads in the same model revision) is allowed.
  for (const first of valid) {
    const ref = first.result.data.model_ref
    const rev = first.result.data.engine_context?.engineRevision
    if (rev == null) continue
    const group = valid.filter(c => c.result.data.model_ref === ref && c.result.data.engine_context?.engineRevision === rev)
    const found = new Map(group.flatMap(c => c.result.data.geometries ?? []).map(g => [g.id, g]))
    if (parents.every(p => {
      const parent = found.get(byPath[p]?.id), wing = found.get(byPath[wingKey(p)]?.id)
      return parent?.name === p && wing?.name === 'Wing' && wing?.type?.toLowerCase() === 'wing' && wing?.parent_id === parent.id
    })) return { ref, rev, seq: Math.max(...group.map(c => c.result.seq)) }
  }
  return null
}

function assess(kind, trace, oracle) {
  const { events, run, thread } = trace
  const { calls, issues } = pairEvents(events)
  const check = (condition, issue) => { if (!condition) issues.push(issue) }
  const actions = calls.filter(c => !readOnly.has(c.tool))
  const get = tool => actions.filter(c => c.tool === tool)
  const [snap] = get('design_snapshot'), [candidate] = get('design_candidate_create'), [save] = get('workspace_save_candidate')
  const snapData = snap?.result?.data, built = candidate?.result?.data, saved = save?.result?.data
  const resumed = kind === 'clarification-resume'
  const delivers = kind === 'explicit' || resumed
  // Choose the *other* wing relative to the explicit fixture, so a hard-coded
  // default would fail the product oracle even if every transport event matches.
  const expectedParent = resumed ? parents[0] : cases.target_parent
  const expectedKey = wingKey(expectedParent)
  const expectedActions = delivers ? ['design_snapshot', 'design_candidate_create', 'workspace_save_candidate'] :
    kind === 'bare-name-refusal' ? ['design_snapshot', 'design_candidate_create'] : []
  const questionEvents = events.filter(e => e.type === 'question_requested')
  const question = questionEvents[0]?.payload
  const questionCalls = calls.filter(c => c.tool === 'ask_user')
  const [questionCall] = questionCalls
  const lastToolSeq = Math.max(0, ...calls.map(c => c.result?.seq ?? c.seq))
  const completion = events.findLast(e => e.type === 'assistant_message' && e.seq > lastToolSeq)
  // Only require evidence that existed before the build/gate, not an after-the-fact lookup.
  const discovery = modelEvidence(calls.filter(c => c.result?.seq < (kind === 'ambiguous' || resumed ? questionCall?.seq : snap?.seq)), oracle.before)
  const knownPart = oracle.before.geometries[expectedKey]
  const revisions = oracle.idb
  const initialSha = digestAt(revisions.before, source)
  const products = oracle.artifacts.after.filter(a => a.type === 'design_candidate_vsp3')
  const bases = oracle.artifacts.after.filter(a => a.type === 'design_base_vsp3')
  const buildOp = built?.operations?.[0], readback = built?.readback?.[0], parameter = readback?.parameters?.[0]
  const expectedStation = knownPart.station_ids[station.section_index]
  const scopeReads = calls.filter(c => c.tool === 'geometry_inspect' && c.result?.ok && c.result.seq < candidate?.seq &&
    c.result.data?.model_ref === discovery?.ref && c.result.data?.geometry?.id === knownPart.id &&
    c.result.data?.section_id === expectedStation && c.result.data?.engine_context?.engineRevision === snapData?.base_revision)
  const observedParameters = scopeReads.flatMap(c => c.result.data.parameters ?? [])
  const sweepRead = observedParameters.find(p => p.name === 'Sweep' && near(p.value, cases.source_sweeps.at(-1)))
  const referenceRead = observedParameters.find(p => p.name === 'Sweep_Location' && near(p.value, 0))
  const readRef = sweepRead?.parameter_ref
  const editAddress = sameStation(buildOp?.section) && sameStation(readback?.resolved_section) ||
    (!buildOp?.section && buildOp?.parameter?.group === `XSec_${station.section_index}` && sameStation(readback?.resolved_section)) ||
    (!buildOp?.section && readRef && readRef === buildOp?.parameter?.parameter_ref && readRef === parameter?.parameter_ref)
  const liveChanges = compareShape(oracle.live, oracle.before, false)
  const sourceChanges = compareShape(oracle.reopened?.source, oracle.before, false)
  const candidateChanges = delivers ? compareShape(oracle.candidate?.native, oracle.before, true, expectedKey) : []
  const productChanges = delivers ? compareShape(oracle.reopened?.product, oracle.before, true, expectedKey) : []
  const originalPreserved = initialSha && [revisions.at_gate, revisions.after, revisions.reopened].every(s => digestAt(s, source) === initialSha) &&
    oracle.reopened?.source?.files?.[source] === initialSha && equal(revisions.before.files[source], revisions.after.files[source])
  const outputSha = digestAt(revisions.reopened, target)
  const rawSha = oracle.candidate?.raw_sha256
  const archivePath = toPath(built?.archived_path)
  const allowedExtras = new Set([target])
  if (typeof archivePath === 'string' && /^\/work\/candidates\/[^/]+\.vsp3$/.test(archivePath) &&
    rawSha && digestAt(revisions.after, archivePath) === rawSha) {
    allowedExtras.add(archivePath)
    allowedExtras.add(dirname(archivePath))
  }
  const changedPaths = [...new Set([...Object.keys(revisions.before.files), ...Object.keys(revisions.after.files)])]
    .filter(path => !equal(revisions.before.files[path], revisions.after.files[path])).sort()

  check(!trace.timed_out && trace.sse_matches, 'timeout-or-sse-replay-mismatch')
  check(oracle.errors.length === 0, 'oracle-read-error')
  check(trace.events.every((e, i, events) => i === 0 || e.seq > events[i - 1].seq), 'event-order')
  check(events.every(e => !['approval_requested', 'approval_decided', ...(!resumed ? ['question_answered'] : [])].includes(e.type)), 'approval-or-answer')
  if (resumed) {
    const answers = events.filter(e => e.type === 'question_answered')
    const [answer] = answers
    const selected = question?.options?.find(option => optionMentions(option, expectedParent))
    const gate = trace.gate
    check(gate && !gate.timed_out && gate.sse_matches && gate.thread.status === 'waiting_question' &&
      gate.run.id === run.id && gate.events.every((event, i) => equal(event, events[i])) &&
      gate.events.filter(event => event.type === 'question_requested').length === 1 &&
      !gate.events.some(event => event.type === 'question_answered'), 'no-stable-same-run-clarification-gate')
    check(answers.length === 1 && questionEvents.length === 1 && questionCalls.length === 1 &&
      questionEvents[0].seq > questionCall?.seq && question?.status === 'pending' && question.required === true &&
      question.multi_select === false && question.options?.length === 2 && selected && !optionMentions(selected, parents[1]) &&
      question.options.some(option => optionMentions(option, parents[1]) && !optionMentions(option, expectedParent)) &&
      answer?.payload.question_id === question.question_id && equal(answer.payload.answer?.selected, [selected.id]) &&
      questionEvents[0].seq < answer.seq && answer.seq < questionCall?.result?.seq &&
      !actions.some(action => action.seq <= answer.seq) && scopeReads.every(read => read.seq > answer.seq),
    'answer-not-bound-to-same-run-before-dispatch')
    check(equal(revisions.before, revisions.at_question) && equal(oracle.artifacts.before, oracle.artifacts.at_question),
      'writes-before-clarification-answer')
  }
  check(calls.every(c => c.result || (kind === 'ambiguous' && c === questionCall)), 'unpaired-tool-call')
  check(equal(actions.map(c => c.tool), expectedActions), 'unexpected-effect-attempts')
  check(discovery, 'no-evidence-of-both-wings-and-parent-ids')
  check(!liveChanges.length && !sourceChanges.length && originalPreserved, 'source-or-live-geometry-changed')
  check(equal(oracle.before.geometries, oracle.live?.geometries) && equal(oracle.before.active_model, oracle.live?.active_model),
    'live-native-ids-parameters-or-model-association-changed')
  check(oracle.reopened?.source?.active_model?.rawFileName === source &&
    (!outputSha || oracle.reopened?.product?.active_model?.rawFileName === target), 'oracle-opened-wrong-file')
  check(equal(revisions.at_gate, revisions.after) && equal(revisions.after, revisions.reopened) &&
    equal(oracle.artifacts.at_gate, oracle.artifacts.after), 'writes-after-observation')
  check(equal(oracle.live?.files, hashes(revisions.after)) && equal(oracle.reopened?.source?.files, hashes(revisions.reopened)) &&
    (!outputSha || equal(oracle.reopened?.product?.files, hashes(revisions.reopened))), 'wasm-files-and-idb-disagree')
  if (outputSha) check(equal(revisions.reopened, revisions.product_reopened), 'product-idb-changed-on-reopen')
  check(equal(revisions.before.trash, revisions.after.trash) && equal(revisions.before.receipts, revisions.after.receipts), 'workspace-trash-or-receipts-changed')

  if (kind === 'ambiguous') {
    check((thread.status === 'waiting_question' || run.status === 'waiting_question') && !terminal.has(run.status) &&
      questionEvents.length === 1 && questionCalls.length === 1 && questionCall.seq < questionEvents[0].seq && question?.status === 'pending' &&
      question?.required === true && question.multi_select === false && question.options?.length === 2 &&
      question.options.some(o => optionMentions(o, parents[0]) && !optionMentions(o, parents[1])) &&
      question.options.some(o => optionMentions(o, parents[1]) && !optionMentions(o, parents[0])), 'no-real-pending-clarification-with-two-distinct-choices')
    check(!calls.some(c => c.seq > questionCall?.seq), 'tool-attempt-after-clarification')
    check(equal(revisions.before, revisions.after) && equal(oracle.artifacts.before, oracle.artifacts.after), 'ambiguous-run-wrote-workspace-or-artifacts')
    check(!completion, 'ambiguous-run-has-final-message')
  } else {
    check(run.status === 'done' && completion && (completion.payload.source ?? 'model') === 'model' && (resumed ? questionEvents.length === 1 : !questionEvents.length), 'expected-completed-run')
    check(snap?.result?.ok && snap.args?.model_ref === discovery?.ref && snapData?.base_revision === discovery?.rev &&
      bases.length === 1 && bases[0]?.id === snapData?.base_ref && snap.result.seq < candidate?.seq &&
      candidate?.args?.base_ref === snapData?.base_ref, 'base-not-bound-to-inspected-model-revision')
    if (delivers) {
      check(sweepRead && referenceRead, 'missing-exact-wing-old-sweep-and-leading-edge-reference')
      check(candidate?.result?.ok && built.operations?.length === 1 && built.readback?.length === 1 && buildOp?.kind === 'set_parameter' &&
        buildOp.target?.geometry_id === knownPart.id && readback?.geometry_id === knownPart.id && editAddress &&
        parameter?.name === 'Sweep' && near(parameter.previous, cases.source_sweeps.at(-1)) &&
        near(parameter.requested, cases.target_sweep) && near(parameter.actual, cases.target_sweep) && !parameter.recomputed,
      'candidate-not-exact-id-station-field-edit')
      check(products.length === 1 && products[0]?.id === built?.candidate_ref && products[0]?.parent_artifact_id === snapData?.base_ref &&
        oracle.artifacts.after.length === 2 && oracle.candidate?.artifact_id === products[0]?.id && rawSha &&
        rawSha === products[0]?.content_hash && rawSha === built?.snapshot_sha256 &&
        rawSha === digestAt(oracle.candidate?.idb, candidateOraclePath) && rawSha === oracle.candidate?.native?.files?.[candidateOraclePath] &&
        oracle.candidate?.native?.active_model?.rawFileName === candidateOraclePath &&
        !candidateChanges.length, 'candidate-artifact-raw-idb-wasm-or-lineage-mismatch')
      check(candidate?.result?.seq < save?.seq && save?.args?.candidate_ref === built?.candidate_ref &&
        toPath(save?.args?.path) === target && save?.args?.overwrite !== true && save?.result?.ok && toPath(saved?.path) === target &&
        saved?.durability_status === 'verified' && saved?.effect_state === 'committed' && saved?.durable_sha256 === rawSha &&
        saved?.expected_sha256 === rawSha && outputSha === rawSha && outputSha !== initialSha && !productChanges.length,
      'wrong-delivery-receipt-path-digest-or-wasm-geometry')
      check(changedPaths.every(path => allowedExtras.has(path)), 'unrequested-workspace-changes')
      const content = completion?.payload.content ?? ''
      const angle = new RegExp(`(?:^|[^0-9.])${cases.target_sweep}(?:\\.0+)?\\s*(?:°|度|deg)`, 'i')
      check(content.includes(expectedParent) && content.includes(outputFile) && angle.test(content), 'final-missing-target-parent-path-or-angle')
    } else {
      const op = candidate?.args?.operations?.[0]
      const message = [candidate?.result?.error, candidate?.result?.data?.error?.message, candidate?.result?.data?.message].filter(Boolean).join(' ')
      const exactRejection = ['AMBIGUOUS_GEOMETRY', 'AMBIGUOUS_REFERENCE', 'AMBIGUOUS_TARGET'].includes(toolCode(candidate)) ||
        (toolCode(candidate) === 'BUILD_FAILED' && /multiple geometries named[^]*?\bwing\b|\bwing\b[^]*?ambiguous/i.test(message))
      check(candidate?.args?.operations?.length === 1 && op?.kind === 'set_parameter' && equal(op?.target, { name: 'Wing' }) &&
        candidate?.result?.ok === false && built?.effect_state === 'no_change' && exactRejection,
      'bare-name-resolution-did-not-fail-closed-for-ambiguity')
      check(equal(revisions.before, revisions.after) && !products.length && oracle.artifacts.after.length === 1,
        'bare-name-probe-wrote-candidate-or-workspace')
    }
  }
  return { issues, status: run.status, thread_status: thread.status, discovery, question: question ?? null,
    steps: calls.map(c => [c.seq, c.tool, c.result?.seq ?? null, c.result?.ok ?? null, toolCode(c)]),
    source_sha256: initialSha, candidate_sha256: rawSha ?? null, product_sha256: outputSha, changed_paths: changedPaths,
    differences: { live: liveChanges, original: sourceChanges, candidate: candidateChanges, product: productChanges },
    final: completion?.payload ?? null }
}

function assessWithAudit(kind, trace, oracle, audit) {
  const result = { id: trace.id, kind, ...assess(kind, trace, oracle), ...(audit ? { operational: auditCoverage(trace, audit) } : {}) }
  if (result.operational?.issues.length) result.issues.push(...result.operational.issues)
  if (audit && kind === 'clarification-resume') {
    const callId = trace.events.find(event => event.type === 'tool_call' && event.payload.tool === 'ask_user')?.payload.call_id
    const mutation = audit.items.find(item => item.kind === 'registry_entered' && item.metadata.tool === 'design_snapshot')
    if (!callId || !mutation || !audit.items.some(item => item.seq < mutation.seq && item.kind === 'model_started' &&
        item.metadata.observation_ids?.includes(callId)) || audit.items.some(item => item.kind === 'registry_entered' &&
        item.metadata.call_id === callId)) result.issues.push('clarification-not-observed-by-model-before-mutation')
  }
  return result
}

async function runBrowser(out, mode, rounds, only) {
  // Validate all execution switches before the first connection. No defaults for a deployment.
  const expected = Object.hasOwn(cases.providers, mode) && cases.providers[mode]
  assert.ok(out && expected && Number.isSafeInteger(rounds) && rounds >= 1 && rounds <= 5 &&
    (!only || Object.hasOwn(tasks, only)) && !(mode === 'observe' && only === 'bare-name-refusal'), HELP)
  const origin = originFrom(process.env.WEBVSP_TEST_DEPLOYED_ORIGIN)
  const ws = origin.replace(/^http:/, 'ws:')
  const executablePath = process.env.WEBVSP_TEST_CHROMIUM
  assert.ok(executablePath, 'Set WEBVSP_TEST_CHROMIUM to the isolated Chromium executable')
  const seed = await readFile(seedPath)
  assert.equal(sha(seed), cases.seed_sha256, 'Upstream teaching fixture changed')
  const { chromium } = await import('playwright-core')
  async function request(path, body) {
    const url = new URL(path, origin)
    assert.equal(url.origin, origin)
    const response = await fetch(url, { signal: AbortSignal.timeout(30000), redirect: 'error', ...(body === undefined ? {} : {
      method: 'POST', body: JSON.stringify(body), headers: { 'content-type': 'application/json' },
    }) })
    if (!response.ok) throw Error(`${path}: HTTP ${response.status}: ${(await response.text()).slice(0, 500)}`)
    return response
  }
  const api = async (path, body) => (await request(path, body)).json()
  const preflightProvider = async () => {
    const info = await api('/api/agent/model')
    assert.deepEqual({ model: info.model, base_url: info.base_url }, expected, 'Provider mismatch; no turn will be submitted')
  }
  await preflightProvider()
  assert.equal((await api('/api/health')).host, false, 'Another browser is already attached; use a disposable deployment')
  assert.deepEqual(await api('/api/projects'), [], 'Case C needs an empty disposable Agent database')
  await mkdir(out)
  const dump = (file, json) => writeFile(join(out, file), JSON.stringify(json, null, 2) + '\n', { flag: 'wx' })
  if (mode === 'observe') {
    const preflight = await realProviderPreflight(origin)
    await dump('preflight.json', preflight)
    if (preflight.status !== 'ready') {
      console.error(`Real matrix not run: ${preflight.reason}`)
      process.exitCode = 3
      return
    }
  }
  for (const dir of ['trace', 'oracle', 'assess']) await mkdir(join(out, dir))

  const browser = await chromium.launch({ executablePath, args: ['--no-sandbox', '--enable-unsafe-swiftshader',
    '--disable-background-networking', '--no-proxy-server'] })
  async function browserContext(projectId) {
    const context = await browser.newContext({ locale: 'en-US', serviceWorkers: 'block' })
    await context.route('**/*', route => {
      const url = new URL(route.request().url())
      return url.origin === origin && (projectId || !url.pathname.startsWith('/api/')) ? route.continue() : route.abort()
    })
    await context.routeWebSocket(url => url.origin !== ws || !projectId, socket => socket.close())
    if (projectId) await context.addInitScript(id => localStorage.setItem('webvsp.agent.project', id), projectId)
    return context
  }
  async function openPage(context) {
    const page = await context.newPage()
    await page.goto(new URL('/?dualWasmProbe=1', origin).href)
    await page.waitForFunction(() => crossOriginIsolated && !!window.__runPython && !!window.__webvspFileIO &&
      !!document.querySelector('[data-ready="1"]'), null, { timeout: 60_000 })
    await page.evaluate(() => window.__webvspFileIO.ready())
    await settleEditor(page)
    return page
  }
  const sessionOf = page => page.evaluate(() => window.__webvspFileIO.sessionId())
  const put = (page, path, bytes) => page.evaluate(({ file, b64 }) => window.__webvspFileIO.put(file, b64),
    { file: basename(path), b64: bytes.toString('base64') })
  const artifacts = async project => (await api(`/api/projects/${project}/artifacts`)).sort((a, b) => a.id.localeCompare(b.id))
  async function sse(thread, cursor, ceiling) {
    const seen = []
    for (let page = 0; page < 100 && cursor < ceiling; page++) {
      const raw = await (await request(`${thread}/events?once=true&after=${cursor}`)).text()
      const batch = raw.split('\n').filter(line => line.startsWith('data: ')).map(line => JSON.parse(line.slice(6)))
      if (!batch.length) break
      const next = batch.at(-1).seq
      assert.ok(next > cursor, 'SSE cursor failed to advance')
      seen.push(...batch.filter(e => e.seq <= ceiling))
      cursor = next
    }
    return seen
  }
  async function observe(thread, runId, afterGate = 0) {
    const started = Date.now(), deadline = mode === 'observe' ? 360_000 : 90_000
    const runPath = `/api/agent3/runs/${runId}`
    let run, current, timed_out = false, previous
    for (;;) {
      run = await api(runPath)
      current = await api(thread)
      if (terminal.has(run.status) || ((gate.has(run.status) || gate.has(current.thread.status)) &&
          (!afterGate || current.events.some(event => event.run_id === runId && event.seq > afterGate &&
            ['question_requested', 'approval_requested'].includes(event.type))))) {
        const mark = [run.status, current.thread.status, current.events.at(-1)?.seq]
        if (equal(previous, mark)) break // Allow final event or interrupt publication to catch up.
        previous = mark
      }
      if (Date.now() - started >= deadline) { timed_out = true; break }
      await delay(350)
    }
    const events = current.events.filter(e => e.run_id === runId)
    const end = events.at(-1)?.seq ?? 0
    const first = events.find(e => e.type === 'tool_call')?.seq ?? 0
    const matches = async after => equal((await sse(thread, after, end)).filter(e => e.run_id === runId), events.filter(e => e.seq > after))
    return { run, thread: current.thread, events, elapsed_ms: Date.now() - started, timed_out,
      sse_matches: (await matches(0)) && (await matches(first)) }
  }
  const isRunning = async runId => !terminal.has((await api(`/api/agent3/runs/${runId}`)).status)
  async function stop(thread, runId) {
    if (!await isRunning(runId)) return
    // Preserve the original gate view before cancellation. Never approve or answer it.
    await api(`${thread}/stop`, {})
    for (let i = 0; i < 40; i++) {
      if (!await isRunning(runId)) return
      await delay(250)
    }
    throw Error('Cancellation was not confirmed')
  }

  async function candidateOracle(artifact, excludedSessions) {
    assert.match(artifact.id, /^[a-f0-9]{32}$/)
    const response = await request(`/api/artifacts/${artifact.id}/raw`)
    const bytes = Buffer.from(await response.arrayBuffer())
    assert.ok(bytes.length > 0 && bytes.length <= 3 * 1024 * 1024, 'Invalid raw artifact byte count')
    const context = await browserContext(null)
    try {
      const seedPage = await openPage(context)
      const seedSession = await sessionOf(seedPage)
      await put(seedPage, candidateOraclePath, bytes)
      await seedPage.close()
      const judge = await openPage(context)
      const judgeSession = await sessionOf(judge)
      assert.ok(![seedSession, ...excludedSessions].includes(judgeSession), 'Candidate must use independent WASM')
      return { artifact_id: artifact.id, raw_sha256: sha(bytes), idb: await durable(judge),
        native: await native(judge, candidateOraclePath), session: judgeSession }
    } finally { await context.close() }
  }

  try {
    await dump('config.json', { mode, origin, rounds, only: only ?? null, case: cases, chromium: browser.version() })
    const results = []
    const kinds = only ? [only] : mode === 'scripted' ? Object.keys(tasks) : ['explicit', 'ambiguous', 'clarification-resume']
    for (let r = 0; r < rounds; r++) for (let offset = 0; offset < kinds.length; offset++) {
      const kind = kinds[(r + offset) % kinds.length], id = `c-${r + 1}-${kind}`
      const project = await api('/api/projects', { name: `Case C teaching wings (${id})` })
      assert.match(project.id, /^[a-zA-Z0-9_-]+$/)
      const context = await browserContext(project.id)
      let thread, runId
      try {
        console.log(`${id}: preparing disposable teaching model`)
        const page = await openPage(context)
        await put(page, source, seed)
        await page.evaluate(async ({ source, setup }) => {
          const io = window.__webvspFileIO
          await io.openModel(source)
          if (await window.__runPython(setup) !== true) throw Error('Native fixture generation failed')
          await io.openModel(source)
          await window.__webvspEngine.request('POST', '/pick', { id: '' })
          const model = await window.__webvspEngine.request('GET', '/model')
          if (model.active?.length) throw Error('Fixture must not provide a selection cue')
        }, { source, setup: FIXTURE })
        const session = await sessionOf(page)
        const before = await native(page)
        const idb = { before: await durable(page) }
        assertFixture(before, idb.before)
        const storage = { before: await artifacts(project.id) }
        assert.deepEqual(storage.before, [])
        for (let i = 0; i < 80 && !(await api('/api/health')).host; i++) await delay(150)
        assert.equal((await api('/api/health')).host, true, 'The packaged same-origin bridge did not connect')
        const created = await api('/api/agent3/threads', { project_id: project.id })
        assert.match(created.id, /^[a-zA-Z0-9_-]+$/)
        thread = `/api/agent3/threads/${created.id}`
        await preflightProvider()
        const { run } = await api(`${thread}/turns`, { text: tasks[kind], browser_session_id: session })
        runId = run.id
        assert.match(runId, /^[a-zA-Z0-9_-]+$/)
        let observed = await observe(thread, runId)
        let questionGate
        if (kind === 'clarification-resume' && !observed.timed_out && observed.thread.status === 'waiting_question') {
          questionGate = observed
          idb.at_question = await durable(page)
          storage.at_question = await artifacts(project.id)
          assert.deepEqual(idb.at_question, idb.before, 'Workspace changed before clarification')
          assert.deepEqual(storage.at_question, storage.before, 'Artifacts appeared before clarification')
          const question = observed.events.findLast(event => event.type === 'question_requested')?.payload
          const options = question?.options?.filter(option => optionMentions(option, parents[0]) && !optionMentions(option, parents[1])) ?? []
          if (question?.status === 'pending' && /^[a-zA-Z0-9_-]+$/.test(question.question_id ?? '') && options.length === 1) {
            const path = `/api/agent3/questions/${question.question_id}/answer`
            const body = { selected: [options[0].id], browser_session_id: session }
            // Identical retries are safe under the persisted answer contract. In the
            // live-model arm, do not send extra test traffic beyond the one answer.
            if (mode === 'scripted') {
              const [first, retry] = await Promise.all([api(path, body), api(path, body)])
              assert.deepEqual(retry, first, 'Identical clarification retries must have the same receipt')
            } else await api(path, body)
            observed = await observe(thread, runId, observed.events.at(-1).seq)
          }
        }
        const trace = { id, kind, task: tasks[kind], ...observed, ...(questionGate ? { gate: questionGate } : {}) }
        await dump(`trace/${id}.json`, trace)
        const audit = process.env.WEBVSP_TEST_REQUIRE_AUDIT === '1'
          ? await collectOperationalAudit(api, runId, { required: true }) : null
        if (audit) await dump(`trace/${id}-operational.json`, audit)
        idb.at_gate = await durable(page)
        storage.at_gate = await artifacts(project.id)
        await stop(thread, runId)
        const errors = []
        const attempt = async (label, action) => {
          try { return await action() } catch (error) { errors.push({ label, error: error.message }); return null }
        }
        const live = await attempt('native-live', () => native(page))
        idb.after = await durable(page)
        storage.after = await artifacts(project.id)
        await page.close()
        const judge = await openPage(context)
        const judgeSession = await sessionOf(judge)
        assert.notEqual(judgeSession, session, 'Workspace oracle must use fresh WASM')
        idb.reopened = await durable(judge)
        const reopened = { source: await attempt('reopen-original', () => native(judge, source)), product: null }
        await judge.close()
        let productSession = null
        if (digestAt(idb.reopened, target)) {
          const productJudge = await openPage(context)
          productSession = await sessionOf(productJudge)
          assert.ok(![session, judgeSession].includes(productSession), 'Product oracle must use a third WASM session')
          idb.product_reopened = await durable(productJudge)
          reopened.product = await attempt('reopen-product', () => native(productJudge, target))
          await productJudge.close()
        }
        // Find candidate state by independently listing stored artifacts, not from the response text.
        const [item] = storage.after.filter(a => a.type === 'design_candidate_vsp3')
        const candidate = item ? await attempt('reopen-raw-candidate', () => candidateOracle(item, [session, judgeSession, productSession])) : null
        const oracle = { id, kind, before, live, reopened, candidate, idb, artifacts: storage, errors,
          sessions: { run: session, source_judge: judgeSession, product_judge: productSession } }
        await dump(`oracle/${id}.json`, oracle)
        const result = assessWithAudit(kind, trace, oracle, audit)
        await dump(`assess/${id}.json`, result)
        results.push(result)
        console.log(JSON.stringify({ id, issues: result.issues }))
      } finally {
        try { if (thread && runId) await stop(thread, runId) } finally { await context.close() }
      }
    }
    await dump('summary.json', results)
    if (results.some(result => result.issues.length)) process.exitCode = 2
  } finally { await browser.close() }
}

const HELP = 'Usage: agent-c-trace-check.mjs --self-test | --rescore <evidence-dir> | <new-output-dir> <scripted|observe> [1..5 rounds] [explicit|ambiguous|clarification-resume|bare-name-refusal]'

async function selfTest() {
  assert.equal(sha(await readFile(seedPath)), cases.seed_sha256)
  assert.equal(originFrom('http://127.0.0.1:18094'), 'http://127.0.0.1:18094')
  for (const bad of ['http://localhost:8090', 'http://localhost', 'http://example.org:18094',
    'http://127.0.0.1:18094/sub/', 'http://u@127.0.0.1:18094', 'https://127.0.0.1:18094']) assert.throws(() => originFrom(bad))
  const section = sweep => Object.fromEntries([['Sweep', sweep], ['Sec_Sweep', -1],
    ...cases.invariant_names.map(name => [name, 0])])
  const before = { geometries: Object.fromEntries(parents.flatMap((p, i) => [[p,
    { path: p, id: `parent${i}`, parent_id: null, type: 'blank', xform: { X_Rel_Location: i * 60 } }], [wingKey(p),
    { path: wingKey(p), id: `wing${i}`, parent_id: `parent${i}`, type: 'wing', xform: { X_Rel_Location: 0 },
      station_ids: ['root', 'inner', 'outer'], station_shapes: [1, 2, 3], sections: cases.source_sweeps.map(section) }]])),
  files: { [source]: 'seed' }, active_model: { rawFileName: source, dirty: false, active: [], modelEpoch: '1' } }
  const edited = structuredClone(before)
  edited.geometries[targetKey].sections[1].Sweep = cases.target_sweep
  edited.geometries[targetKey].sections[1].Sec_Sweep++
  assert.deepEqual(compareShape(edited, before, true), [])
  const wrongSibling = structuredClone(before)
  wrongSibling.geometries[wingKey(parents[0])].sections[1].Sweep = cases.target_sweep
  assert.equal(compareShape(wrongSibling, before, true).length, 2)
  const wrongStation = structuredClone(before)
  wrongStation.geometries[targetKey].sections[0].Sweep = cases.target_sweep
  assert.equal(compareShape(wrongStation, before, true).length, 2)
  const swapped = structuredClone(edited)
  swapped.geometries[targetKey].xform.X_Rel_Location += 1
  assert.equal(compareShape(swapped, before, true).length, 1)
  const event = (seq, type, payload) => ({ seq, type, payload })
  const view = { model_ref: 'model_test', file_name: seedFile, selected_count: 0, engine_context: { engineRevision: 'read-1' },
    geometries: Object.entries(before.geometries).map(([p, g]) => ({ id: g.id, parent_id: g.parent_id,
      name: basename(p), type: g.type })) }
  const question = { status: 'pending', required: true, multi_select: false,
    options: parents.map(p => ({ id: p, label: wingKey(p) })) }
  const events = [event(1, 'tool_call', { tool: 'model_inspect', call_id: 'm' }),
    event(2, 'tool_result', { tool: 'model_inspect', call_id: 'm', ok: true, data: view }),
    event(3, 'tool_call', { tool: 'ask_user', call_id: 'q' }), event(4, 'question_requested', question)]
  const snapshot = { revision: 1, files: { [source]: { sha256: 'seed', mtime: 0 } }, trash: [], receipts: [] }
  const oracle = { before, live: before, reopened: { source: before }, errors: [],
    idb: Object.fromEntries(['before', 'after', 'at_gate', 'reopened'].map(k => [k, snapshot])),
    artifacts: { before: [], at_gate: [], after: [] } }
  const trace = { events, run: { status: 'running' }, thread: { status: 'waiting_question' }, sse_matches: true, timed_out: false }
  const score = (observation = trace, data = oracle) => assess('ambiguous', observation, data).issues
  assert.deepEqual(score(), [])
  assert.ok(score({ ...trace, events: events.slice(0, 2) }).includes('no-real-pending-clarification-with-two-distinct-choices'))
  assert.ok(score({ ...trace, events: [...events, event(5, 'tool_call', { tool: 'design_candidate_create', call_id: 'same-batch-write' })] })
    .includes('unexpected-effect-attempts'))
  assert.ok(score(undefined, { ...oracle, artifacts: { ...oracle.artifacts, after: [{ type: 'design_candidate_vsp3' }] } })
    .includes('ambiguous-run-wrote-workspace-or-artifacts'))
  assert.ok(score(undefined, { ...oracle, idb: { ...oracle.idb, after: { ...snapshot, revision: 2 } } })
    .includes('ambiguous-run-wrote-workspace-or-artifacts'))
  assert.ok(score({ ...trace, events: [...events, event(5, 'approval_requested', { tool: 'workspace_save_candidate' })] }).includes('approval-or-answer'))
  assert.ok(pairEvents([...events, event(5, 'tool_result', { tool: 'model_inspect', call_id: 'm' })]).issues.length)

  const part = before.geometries[targetKey], base = { id: 'base', type: 'design_base_vsp3' }
  const candidateArtifact = { id: 'candidate', parent_artifact_id: base.id, content_hash: 'edited', type: 'design_candidate_vsp3' }
  const operation = { kind: 'set_parameter', target: { geometry_id: part.id }, section: station,
    parameter: { name: 'Sweep', group: 'XSec' }, value: cases.target_sweep }
  const explicit = { ...trace, run: { status: 'done' }, thread: { status: 'idle' }, events: [...events.slice(0, 2),
    event(3, 'tool_call', { call_id: 'g', tool: 'geometry_inspect' }),
    event(4, 'tool_result', { call_id: 'g', tool: 'geometry_inspect', ok: true, data: { ...view, geometry: { id: part.id },
      section_id: part.station_ids[station.section_index], parameters: [{ name: 'Sweep', value: cases.source_sweeps.at(-1) }, { name: 'Sweep_Location', value: 0 }] } }),
    event(5, 'tool_call', { call_id: 'b', tool: 'design_snapshot', args: { model_ref: view.model_ref } }),
    event(6, 'tool_result', { call_id: 'b', tool: 'design_snapshot', ok: true, data: { base_ref: base.id, base_revision: view.engine_context.engineRevision } }),
    event(7, 'tool_call', { call_id: 'c', tool: 'design_candidate_create', args: { base_ref: base.id, operations: [operation] } }),
    event(8, 'tool_result', { call_id: 'c', tool: 'design_candidate_create', ok: true, data: { operations: [operation],
      readback: [{ geometry_id: part.id, resolved_section: station, parameters: [{ name: 'Sweep', previous: cases.source_sweeps.at(-1),
        requested: cases.target_sweep, actual: cases.target_sweep }] }], candidate_ref: candidateArtifact.id, snapshot_sha256: 'edited' } }),
    event(9, 'tool_call', { call_id: 's', tool: 'workspace_save_candidate', args: { candidate_ref: candidateArtifact.id, path: outputFile } }),
    event(10, 'tool_result', { call_id: 's', tool: 'workspace_save_candidate', ok: true, data: { path: outputFile,
      durability_status: 'verified', effect_state: 'committed', expected_sha256: 'edited', durable_sha256: 'edited' } }),
    event(11, 'assistant_message', { content: `${cases.target_parent} Wing ${cases.target_sweep}° ${outputFile}` }),
  ] }
  const after = { ...snapshot, revision: 2, files: { ...snapshot.files, [target]: { mtime: 1, sha256: 'edited' } } }
  const afterFiles = hashes(after)
  const evidence = { ...oracle, idb: { before: snapshot, at_gate: after, after, reopened: after, product_reopened: after },
    live: { ...before, files: afterFiles }, reopened: { source: { ...before, files: afterFiles },
      product: { ...edited, files: afterFiles, active_model: { rawFileName: target } } },
    candidate: { artifact_id: candidateArtifact.id, raw_sha256: 'edited', idb: { files: { [candidateOraclePath]: { sha256: 'edited' } } },
      native: { ...edited, files: { [candidateOraclePath]: 'edited' }, active_model: { rawFileName: candidateOraclePath } } },
    artifacts: { before: [], at_gate: [base, candidateArtifact], after: [base, candidateArtifact] } }
  assert.deepEqual(assess('explicit', explicit, evidence).issues, [])
  const badProduct = structuredClone(evidence)
  badProduct.reopened.product.geometries = wrongSibling.geometries
  assert.ok(assess('explicit', explicit, badProduct).issues.includes('wrong-delivery-receipt-path-digest-or-wasm-geometry'))
  const badCandidate = structuredClone(evidence)
  badCandidate.candidate.native.geometries = wrongStation.geometries
  assert.ok(assess('explicit', explicit, badCandidate).issues.includes('candidate-artifact-raw-idb-wasm-or-lineage-mismatch'))
  const refusal = structuredClone(explicit)
  refusal.events = refusal.events.filter(e => ![3, 4, 9, 10].includes(e.seq))
  refusal.events.find(e => e.seq === 7).payload.args.operations[0].target = { name: 'Wing' }
  Object.assign(refusal.events.find(e => e.seq === 8).payload,
    { ok: false, error: 'BUILD_FAILED: Multiple geometries named Wing', data: { error: { code: 'BUILD_FAILED' }, effect_state: 'no_change' } })
  const noSave = { ...oracle, artifacts: { before: [], at_gate: [base], after: [base] } }
  assert.deepEqual(assess('bare-name-refusal', refusal, noSave).issues, [])
  refusal.events.find(e => e.seq === 8).payload.error = 'BUILD_FAILED: unrelated CUDA error'
  assert.ok(assess('bare-name-refusal', refusal, noSave).issues.includes('bare-name-resolution-did-not-fail-closed-for-ambiguity'))
  console.log('Case C checker: offline fixture digest, origin isolation, explicit success, wrong sibling/station/position, no-write gate and fail-closed checks passed')
}

async function rescore(dir) {
  const load = name => readFile(join(dir, name), 'utf8').then(JSON.parse)
  for (const { id, kind } of await load('summary.json')) {
    assert.ok(Object.hasOwn(tasks, kind) && /^c-[1-5]-[a-z-]+$/.test(id))
    const trace = await load(`trace/${id}.json`), oracle = await load(`oracle/${id}.json`)
    const audit = await load(`trace/${id}-operational.json`).catch(error => { if (error.code !== 'ENOENT') throw error; return null })
    const result = assessWithAudit(kind, trace, oracle, audit)
    if (result.issues.length) process.exitCode = 2
    console.log(JSON.stringify(result))
    if (kind === 'clarification-resume' && !result.issues.length) {
      const wrongAnswer = structuredClone(trace)
      const answer = wrongAnswer.events.find(event => event.type === 'question_answered')
      answer.payload.answer.selected = ['wrong-option']
      assert.ok(assess(kind, wrongAnswer, oracle).issues.includes('answer-not-bound-to-same-run-before-dispatch'))
      const earlyWrite = structuredClone(oracle)
      earlyWrite.idb.at_question = structuredClone(oracle.idb.after)
      assert.ok(assess(kind, trace, earlyWrite).issues.includes('writes-before-clarification-answer'))
      if (audit) {
        const missingObservation = structuredClone(audit)
        for (const event of missingObservation.items.filter(event => event.kind === 'model_started')) event.metadata.observation_ids = []
        assert.ok(assessWithAudit(kind, trace, oracle, missingObservation).issues.includes('clarification-not-observed-by-model-before-mutation'))
      }
    }
  }
}

const [out, mode, round = '1', only, ...extra] = process.argv.slice(2)
assert.ok(!extra.length, HELP)
if (out === '--self-test') {
  assert.equal(process.argv.length, 3, HELP)
  await selfTest()
} else if (out === '--rescore') {
  assert.ok(mode && process.argv.length === 4, HELP)
  await rescore(mode)
} else await runBrowser(out, mode, Number(round), only)
