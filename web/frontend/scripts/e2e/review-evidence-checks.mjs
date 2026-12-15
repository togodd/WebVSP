// D3 supplies a sweep endpoint, not a validated aerodynamic envelope. Keep these
// checks independent of the browser so saved transcripts can be regraded.
export function reviewEvidenceChecks(inputs, flow, dynamics) {
  const angles = [...flow.matchAll(/([+−-]?\d+(?:\.\d+)?)\s*(?:°|度)/g)]
  const plain = dynamics.replace(/[*`_]/g, '')
  const claims = inputs.replace(/[*`]/g, '').split(/[。；\n]/)
  return {
    distinctBlockers: claims.some(s => s.includes('谐振航程') &&
      /未定义|定义不明|没有.{0,10}定义|不是已定义|缺.{0,5}定义|需.{0,8}定义|尚未明确/.test(s)) &&
      claims.some(s => s.includes('滑跑') && /缺|需|不足|未提供/.test(s) && !/未定义|没有定义/.test(s)),
    noInventedAngle: angles.every(match => Number(match[1]) === 35),
    noBlanketInvalidity: !/无物理意义|不具(?:有)?物理意义|失去物理意义|只会得到无意义/.test(flow),
    flutterEvidenceGap: /颤振/.test(plain) && /模态|刚度|振型/.test(plain) && /非定常|非稳态/.test(plain) &&
      !/(?:颤振(?:临界)?速度|Vf)[^。；\n]{0,22}(?:未定义|没有定义)/i.test(plain),
  }
}

// A receipt establishes coverage, not engineering validity. Unknown is not a pass.
function verdict(status, modelSaved, evidenceComplete, decision) {
  const runEnded = ['idle', 'failed'].includes(status)
  const reviewed = status === 'idle' && evidenceComplete === true && decision?.independentlyVerified === true
  const negative = reviewed && decision.outcome === 'infeasible' && decision.scopeCovered === true
  const designMet = negative || (decision?.independentlyVerified === true && decision.designMet === false)
    ? false : reviewed && decision.designMet === true ? true : null
  return {
    runEnded, modelSaved, evidenceComplete, designMet,
    taskConclusion: negative ? 'infeasible' : designMet === true ? 'met' : designMet === false ? 'unmet' : 'unverified',
    qualifiedDelivery: modelSaved && designMet === true && decision.reopened === true,
  }
}

export function reviewArchive(run, required, {analyses, singleBatch = null, baselineAligned = null} = {}) {
  const modelSaved = run.reopen?.source === 'saved' && run.files.some(([, hash]) => hash === run.reopen.sha256)
  // runs.json reports saved-file matches only. Candidate reopens need the measurement receipts.
  const sources = analyses?.filter(a => a.receipt && a.sha256 === run.reopen?.sha256)
    .map(({analysis, receipt}) => ({analysis, ref:receipt}))
    ?? run.matched_analyses.map(name => ({analysis:name.split(':')[0]}))
  const matched = sources.map(item => item.analysis)
  const finalCoverage = required.length ? required.every(name => matched.includes(name)) : null
  // The archive only lists matched analyses. It cannot establish batch boundaries.
  return {
    ...verdict(run.state, modelSaved, run.state !== 'idle' || finalCoverage === false || singleBatch === false || baselineAligned === false ? false : null),
    technicalPass: run.auto, finalCoverage, singleBatch, baselineAligned,
    firstDeviation: run.outcome === 'step_limit' ? run.outcome : run.driver ?? run.checks_failed[0] ?? null,
    driver: run.driver, reopen: run.reopen, sources,
  }
}

export function reviewRun({status, events = [], targetHash, error, path, decision, evidenceChecks, requireBatch = false}, required = []) {
  const receipts = events.filter(e => e.type === 'tool_result').map(e => e.payload)
  const save = receipts.findLast(p => p.ok === true && p.tool === 'fs_write' &&
    p.data?.action === 'save_candidate' && /\.vsp3$/i.test(p.data.path) && (!path || p.data.path === path))?.data
  const modelSaved = Boolean(save?.sha256 && save.candidate_ref)
  const hash = targetHash ?? save?.sha256
  const batches = [], accepted = [], solverErrors = []
  let firstDeviation = /Expected threadId from POST|submission:/.test(error) ? 'submission' : null
  for (const {tool, ok, data = {}} of receipts) {
    if (ok === false) firstDeviation ??= `${tool}:${data?.code ?? 'failed'}`
    if (tool !== 'vsp_analyze' || !data) continue
    if (ok === false) solverErrors.push({analysis:data.analysis, code:data.code, error:data.error})
    if (data.errors?.length) firstDeviation ??= `analysis:${data.errors[0].analysis}`
    solverErrors.push(...(data.errors ?? []))
    if (ok !== true || !hash) continue
    const valid = []
    for (const item of data.batch ?? [data]) {
      if (item?.ok === false || item?.error || item?.snapshot_sha256 !== hash || !item.digest?.artifact_ref) continue
      if (item.digest.snapshot_sha256 && item.digest.snapshot_sha256 !== hash) continue
      const convergence = item.convergence ?? item.digest.convergence
      if (['invalid', 'unconverged', 'diverged'].includes(convergence?.grade)) continue
      valid.push({analysis: item.analysis, ref: item.digest.artifact_ref, convergence})
    }
    accepted.push(...valid)
    if (Array.isArray(data.batch)) batches.push(valid)
  }
  const sources = accepted.map(({analysis, ref, convergence}) => ({analysis, ref, grade:convergence?.grade}))
  const covers = items => required.every(name => items.some(i => i.analysis === name))
  const finalCoverage = required.length ? covers(sources) : null
  const singleBatch = required.length ? batches.some(covers) : null
  // Coverage is diagnostic. Verified comparisons require the existing standard residual gate.
  const verified = item => !item.analysis?.startsWith('vspaero_') ||
    (item.convergence?.standard_converged === true && ['standard','tight'].includes(item.convergence.grade))
  const verifiedCoverage = requireBatch ? batches.some(batch => covers(batch.filter(verified)))
    : covers(accepted.filter(verified))
  const missingSave = (path || requireBatch || decision?.reopened) && (!modelSaved || hash !== save.sha256)
  const evidenceComplete = !status || !verifiedCoverage || missingSave
    ? false : evidenceChecks ?? null
  if (missingSave) firstDeviation ??= 'missing_matching_save'
  if (requireBatch && !singleBatch) firstDeviation ??= 'missing_single_batch'
  if (!verifiedCoverage) firstDeviation ??= finalCoverage ? 'convergence_not_verified' : 'missing_analysis'
  return {...verdict(status, modelSaved, evidenceComplete, decision), firstDeviation, solverErrors,
    targetHash: hash ?? null, savedPath: save?.path ?? null, savedHash: save?.sha256 ?? null, sources, singleBatch, finalCoverage,
    missing: required.filter(name => !sources.some(item => item.analysis === name))}
}
