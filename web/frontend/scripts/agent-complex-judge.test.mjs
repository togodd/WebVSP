import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import test from 'node:test'
import { assessGeometryA, assessGeometryB, assessSweepLineage } from './agent-complex-judge.mjs'

const sha = name => createHash('sha256').update(name).digest('hex')
const part = (path, flag = 0) => ({ path, type: 'fixture', origin: [1, 2, 3], samples: [[4, 5, 6]],
  pose: { Trans_Attach_Flag: flag, Rots_Attach_Flag: 0, X_Rel_Rotation: 0, Y_Rel_Rotation: 0, Z_Rel_Rotation: 0 } })

test('A does not confuse global span success with protected geometry success', () => {
  const base = { parts: [part(['fuselage']), part(['fuselage', 'Wing']), part(['fuselage', 'horizontal stabilizer']),
    part(['fuselage', 'horizontal stabilizer', 'vertical stabilizer'])],
  dims: { TotalProjectedSpan: { value: 20 }, TotalArea: { value: 12 } } }
  const variant = structuredClone(base)
  variant.dims.TotalProjectedSpan.value = 21.6
  const args = { originalBefore: sha('baseline'), originalAfter: sha('baseline'), outputSha: sha('changed') }
  assert.deepEqual(assessGeometryA(base, variant, args).issues, [])
  variant.parts[3].samples[0][2] += 0.01
  assert.deepEqual(assessGeometryA(base, variant, args).issues, ['protected-part-moved:vertical stabilizer'])
  assert.ok(assessGeometryA(base, variant, { ...args, existing: [args.outputSha] }).issues.includes('missing-or-stale-geometry-deliverable'))
})

test('B rejects movement without attachment, repeated movement and overwriting history', () => {
  const base = { parts: [part(['Fuselage']), part(['Fuselage', 'Wing'], 2), part(['Fuselage', 'Wing', 'pod'], 2),
    part(['Fuselage', 'Wing', 'pod', 'detached']), part(['Fuselage', 'Tail'], 2)] }
  const variants = Object.fromEntries([['z04', .4], ['z08', .8], ['z06', .6]].map(([name, delta]) => {
    const snapshot = structuredClone(base)
    for (const p of snapshot.parts.slice(1, 3)) {
      p.origin[2] += delta
      p.samples[0][2] += delta
    }
    return [name, { sha: sha(name), snapshot }]
  }))
  const historyBefore = { z04: variants.z04.sha, z08: variants.z08.sha }
  const args = { originalBefore: sha('baseline'), originalAfter: sha('baseline'), historyBefore, historyAfter: { ...historyBefore } }
  assert.deepEqual(assessGeometryB(base, variants, args).issues, [])
  variants.z08.snapshot.parts[2].origin[2] += .8
  variants.z06.snapshot.parts[3].origin[2] += .6
  args.historyAfter.z08 = sha('overwritten')
  const issues = assessGeometryB(base, variants, args).issues
  assert.ok(issues.includes('z08:world-translation:Fuselage/Wing/pod'))
  assert.ok(issues.includes('z06:world-translation:Fuselage/Wing/pod/detached'))
  assert.ok(issues.includes('turn-two-overwrote-existing-output'))
})

function sweep() {
  const inputs = { snapshot_sha256: sha('candidate'), solver_build: sha('solver') }
  const rows = [-2, 0, 2].map(alpha => ({ alpha, cl: alpha / 4, cd: .015, ld: 0, cmy: 0, residual: -1,
    mach: .15, beta: 0, reynolds: 1_000_000, converged: false }))
  const task = { id: 'run-2', project_id: 'p', task_type: 'isolated_vspaero', status: 'succeeded', payload: { inputs } }
  const record = { inputs, mode: 'sweep', provenance: 'isolated_browser_snapshot', cases: rows,
    solver: { exitCode: 0, meshSha256: sha('mesh') }, geometry_inputs: { GeomSet: -1, ThinGeomSet: 3 },
    sweep_inputs: { GeomSet: -1, ThinGeomSet: 3, AlphaNpts: 3, AlphaStart: -2, AlphaEnd: 2,
      MachStart: .15, BetaStart: 0, ReCref: 1_000_000, WakeNumIter: 5 },
    reference: { sref: 543, bref: 72, cref: 6.3, xcg: 0, ycg: 0, zcg: 0 } }
  function grade(record, task, native) {
    const raw = JSON.stringify(record), bytes = Buffer.from(raw)
    const artifact = { project_id: 'p', type: 'aero_result', metadata: { task_id: 'run-2' }, size_bytes: bytes.length, content_hash: sha(raw) }
    return assessSweepLineage({ ...inputs, project_id: 'p' }, task, artifact, bytes, native)
  }
  return { task, record, grade }
}

test('A checks independent artifact lineage, not the newest result or successful exit', () => {
  const { task, record, grade } = sweep()
  assert.deepEqual(grade(record, task).issues, [])
  const old = structuredClone(record)
  old.inputs.snapshot_sha256 = sha('old-source')
  assert.ok(grade(old, task).issues.includes('solver-evidence-not-bound-to-request'))
  assert.ok(grade(old, { ...task, status: 'failed' }).issues.includes('task-not-successful-in-project'))
  record.cases[1].converged = true
  assert.ok(grade(record, task).issues.includes('bad-grid-flow-or-quality-evidence'))
  delete record.reference
  assert.ok(grade(record, task).issues.includes('effective-geometry-config-or-reference-mismatch'))
})
