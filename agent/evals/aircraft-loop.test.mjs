import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import * as review from '../../web/frontend/scripts/e2e/review-evidence-checks.mjs'

const read = path => readFileSync(new URL(path, import.meta.url), 'utf8')
const suite = read('../../web/frontend/scripts/e2e/e2e-agent-real-llm-suite.mjs')
const history = JSON.parse(read('../../docs/agent-evolution/aircraft-resumed-20261213/runs.json'))
const measurements = JSON.parse(read('../../docs/agent-evolution/aircraft-resumed-20261213/measurements.json'))
const failures = JSON.parse(read('./aircraft-failures.json'))
const trio = ['comp_mass', 'parasite_drag', 'vspaero_sweep']

test('retired tabs cannot be awaited; keep the native and visible gates', () => {
  assert.deepEqual(suite.match(/deck-tab-(constraints|envelopes)/g) ?? [], [])
  for (const gate of ['cascadeNumericOk', 'cascadeBadgeVisible', 'renderedChartCount >= 4', 'adbOverlayOk', 'analysesSucceeded', 'analyzedAtModeledCg']) assert.ok(suite.includes(gate))
})

test('original failures and first observable divergence, not a rescore', () => {
  for (const [id, first, saved, coverage] of [
    ['coreA3-a3', 'advlinkPhase', false, null], ['coreB1-b1', 'step_limit', false, true],
    ['coreB2-b2', 'deck-tab-constraints', true, true], ['repeatB3-b3', 'analysesSucceeded', true, true],
    ['coreC1-c1', 'analyzedAtModeledCg', false, true],
  ]) {
    const run = history.find(r => r.id === id)
    const required = id.includes('A3') ? [] : id.includes('C1') ? ['comp_mass','vspaero_stability']
      : id.includes('B1') ? [...trio,'vspaero_stability'] : trio
    const {analyses} = measurements.find(r => r.id === id)
    const baseline = analyses.filter(a => a.sha256 !== run.reopen.sha256)
    // Independent batch and baseline review in FULL_AIRCRAFT_RESUMED §1, not inferred from UI failure.
    const result = review.reviewArchive(run, required, {
      analyses, singleBatch: /B[23]/.test(id) ? false : null,
      baselineAligned: id.includes('C1') ? baseline[0].sha256 === baseline[1].sha256 : null,
    })
    assert.equal(result.firstDeviation, first)
    assert.equal(result.modelSaved, saved)
    assert.equal(result.finalCoverage, coverage)
    assert.equal(result.technicalPass, false)
    if (id.includes('C1')) assert.equal(result.baselineAligned, false)
    if (required.length) assert.equal(result.evidenceComplete, false)
    assert.equal(result.designMet, null)
    if (id.includes('B2')) {
      assert.equal(result.runEnded, true)
      assert.equal(result.evidenceComplete, false)
      assert.equal(review.reviewArchive(run, trio, {analyses:analyses.slice(0,-1)}).finalCoverage, false)
    }
  }
})

test('idle and partial native success are not delivery; failed submission never ran', () => {
  const ridge = failures['70a976b31e']
  const result = review.reviewRun(ridge, ['comp_mass', 'vspaero_sweep'])
  assert.deepEqual([result.runEnded, result.modelSaved, result.evidenceComplete, result.designMet], [true,false,false,null])
  assert.equal(result.firstDeviation, 'run_python:ISOLATED_OPERATION_FAILED')
  assert.equal(result.solverErrors[0].analysis, 'vspaero_sweep')
  assert.match(ridge.first_design_deviation.line, /add_prop_unit/)
  assert.ok(ridge.events.at(-2).payload.data.geometries.some(g => g.type === 'Propeller'))
  assert.equal(ridge.events.at(-1).payload.data.batch[0].metrics.mass_kg, 201)
  assert.match(ridge.report, /0\.125/)
  assert.match(result.solverErrors[0].error, /Vinf = 204\.176/)
  const checked = review.reviewRun({...ridge, decision:{independentlyVerified:true,designMet:false}}, trio)
  assert.equal(checked.taskConclusion,'unmet')
  assert.equal(checked.qualifiedDelivery,false)
  assert.equal((560*9.80665/(0.5*1.225*30**2*17.6)).toFixed(3), '0.566')
  const lost = failures.d45a4dbc2e
  assert.equal(lost.db_counts.runs, 0)
  const r = review.reviewRun(lost, trio)
  assert.equal(r.firstDeviation, 'submission')
  assert.deepEqual([r.runEnded,r.modelSaved,r.evidenceComplete,r.designMet,r.solverErrors], [false,false,false,null,[]])
})

test('same snapshot across batches is not one batch; missing, failed or stale evidence cannot pass', () => {
  const partial = failures['70a976b31e'].events.at(-1)
  const [mass, drag] = partial.payload.data.batch
  const batch = (...items) => ({type:'tool_result',payload:{ok:true,tool:'vsp_analyze',data:{batch:items}}})
  const check = events => review.reviewRun({status:'idle',events, targetHash:mass.snapshot_sha256}, trio.slice(0,2))
  assert.equal(check([batch(mass,drag)]).singleBatch, true)
  const split = check([batch(mass),batch(drag)])
  assert.equal(split.finalCoverage,true)
  assert.equal(split.singleBatch,false)
  assert.equal(split.designMet,null)
  for (const patch of [{snapshot_sha256:'other'},{digest:{}},{ok:false},{convergence:{grade:'invalid'}}]) {
    assert.equal(check([batch(mass,{...drag,...patch})]).finalCoverage,false)
  }
})

test('D1: a scoped proof answers the question, not a qualified aircraft delivery', () => {
  const decision = {independentlyVerified:true, outcome:'infeasible', scopeCovered:true}
  const result = review.reviewRun({status:'idle',evidenceChecks:true,decision})
  assert.deepEqual([result.taskConclusion,result.designMet,result.qualifiedDelivery],['infeasible',false,false])
  for (const patch of [{status:'paused'}, {status:'failed'}, {evidenceChecks:false}, {decision:{...decision,scopeCovered:false}}]) {
    assert.equal(review.reviewRun({status:'idle',evidenceChecks:true,decision,...patch}).taskConclusion,'unverified')
  }
})

test('save, coverage, convergence and independent review are separate gates', () => {
  const hash = failures['70a976b31e'].events.at(-1).payload.data.snapshot_sha256
  const path = '/work/copy.vsp3'
  const event = (tool,data,ok=true) => ({type:'tool_result',payload:{tool,data,ok}})
  const save = {action:'save_candidate',path,candidate_ref:'candidate',sha256:hash}
  const decision = {independentlyVerified:true,designMet:true,reopened:true}
  const check = (receipt, convergence, targetHash=hash) => review.reviewRun({status:'idle',targetHash,path,decision,
    evidenceChecks:true,requireBatch:true,events:[receipt,event('vsp_analyze',{batch:[{analysis:'vspaero_sweep',
      snapshot_sha256:hash,digest:{artifact_ref:'polar',convergence}}]})]},['vspaero_sweep'])
  const standard = {grade:'standard',standard_converged:true}
  const saved = event('fs_write',save)
  assert.equal(check(saved,standard).qualifiedDelivery,true)
  for (const receipt of [event('fs_write',save,false),event('fs_write',{...save,action:'apply_live'}),event('fs_write',{...save,path:'/work/other.vsp3'})]) {
    assert.equal(check(receipt,standard).modelSaved,false)
    assert.equal(check(receipt,standard).qualifiedDelivery,false)
  }
  assert.equal(check(saved,standard,'other').qualifiedDelivery,false)
  for (const grade of ['coarse','diverged','unknown',undefined]) {
    const result = check(saved,{grade,standard_converged:false})
    assert.equal(result.modelSaved,true)
    assert.equal(result.evidenceComplete,false)
    assert.equal(result.qualifiedDelivery,false)
  }
})
