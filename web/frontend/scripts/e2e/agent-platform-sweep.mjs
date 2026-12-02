import assert from 'node:assert/strict'

export function savedSweep(entries, sha256) {
  // The artifact index is in creation order. Earlier experiments are not the
  // evidence for the delivered configuration.
  return entries.findLast(({ artifact, record }) => artifact.type === 'native_analysis_json' &&
    record.analysis === 'vspaero_sweep' && record.snapshot_sha256 === sha256)
}

function axis(inputs, start, end, count) {
  const [lo, hi, n] = [inputs[start], inputs[end], inputs[count]]
  assert.ok(Number.isFinite(lo) && Number.isFinite(hi) && Number.isInteger(n) &&
    n >= 1 && n <= 41 && (n === 1 ? lo === hi : lo < hi), `Invalid effective sweep axis: ${start}`)
  return Array.from({ length: n }, (_, i) => n === 1 ? lo : lo + i * (hi - lo) / (n - 1))
}

function optionsForRun({ effective_inputs }) {
  const inputs = effective_inputs?.sweep
  assert.ok(inputs, 'Missing effective native sweep inputs')
  const alpha = axis(inputs, 'AlphaStart', 'AlphaEnd', 'AlphaNpts')
  const beta = axis(inputs, 'BetaStart', 'BetaEnd', 'BetaNpts')
  const mach = axis(inputs, 'MachStart', 'MachEnd', 'MachNpts')
  const reynolds = axis(inputs, 'ReCref', 'ReCrefEnd', 'ReCrefNpts')
  const keys = ['Vinf', 'Rho', 'Xcg', 'Ycg', 'Zcg', 'RefFlag', 'GeomSet', 'ThinGeomSet', 'NumWakeNodes']
  if (inputs.RefFlag === 0) keys.push('Sref', 'bref', 'cref')
  if (inputs.FixedWakeFlag === 0) keys.push('WakeNumIter')
  return {
    analysis: 'vspaero_sweep',
    settings: Object.fromEntries(keys.filter(k => Number.isFinite(inputs[k])).map(k => [k, inputs[k]])),
    conditions: { alpha_start_deg: alpha[0], alpha_end_deg: alpha.at(-1), alpha_points: alpha.length },
    flight_grid: { beta_deg: beta, mach, reynolds },
  }
}

export function savedSweepOptions(record) {
  const control = record.effective_inputs?.flight_grid?.control
  if (!control) {
    assert.ok(!record.data?.runs, 'Missing effective control axis')
    return optionsForRun(record)
  }
  const runs = record.data?.runs
  const deltas = control.deflection_deg
  assert.ok(Number.isInteger(control.group_index) && control.group_index >= 0 &&
    Array.isArray(deltas) && deltas.length > 0 && deltas.every(Number.isFinite) &&
    new Set(deltas).size === deltas.length && runs?.length === deltas.length, 'Invalid control grid receipt')
  const options = optionsForRun(runs[0])
  for (const [i, run] of runs.entries()) {
    assert.deepEqual(run.control, { group_index: control.group_index, deflection_deg: deltas[i] })
    assert.deepEqual(optionsForRun(run), options, 'Control runs disagree on the effective flight grid or settings')
  }
  options.flight_grid.control = control
  return options
}

// Executed in Chromium, separately from the solver run recorded by the agent.
export async function rerunSavedSweep({ b64, options }) {
  const api = window.__webvspIsolated
  api.disposeIsolatedEngines()
  try {
    const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0))
    const { snapshot_sha256, data, effective_inputs, solver_launches } = await api.runIsolatedNativeAnalysis(
      { bytes, name: 'independent-reopen' }, options, { timeoutMs: 240000 })
    return { snapshot_sha256, data, effective_inputs, solver_launches }
  } finally {
    api.disposeIsolatedEngines()
  }
}

export function bemHeader(bytes) {
  const [header, sections, blades, diameter, ...rest] = bytes.subarray(0, 512).toString('utf8').split(/\r?\n/)
  const read = (line, prefix) => line?.startsWith(prefix) ? Number(line.slice(prefix.length).trim()) : NaN
  const count = read(sections, 'Num_Sections:'), numBlade = read(blades, 'Num_Blade:'), diam = read(diameter, 'Diameter:')
  const normal = rest.find(line => line.startsWith('Normal:'))?.slice(7).split(',').map(Number)
  if (header !== '...BEM Propeller...' || !Number.isInteger(count) || count < 2 ||
    !Number.isInteger(numBlade) || numBlade < 1 || !Number.isFinite(diam) || diam <= 0 ||
    normal?.length !== 3 || !normal.every(Number.isFinite)) return null
  return { sections: count, blades: numBlade, diameter: diam, normal }
}
