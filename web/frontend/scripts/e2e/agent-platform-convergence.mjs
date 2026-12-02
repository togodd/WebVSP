// Provider-free native replay of the E2/E8 convergence policy.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { readFile, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'
import { conventionalFixture, reopenModel, taillessFixture } from './agent-platform-fixtures.mjs'
import { rerunSavedSweep, savedSweepOptions } from './agent-platform-sweep.mjs'

const origin = new URL(process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5197').origin
assert.ok(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname))
const evals = new URL('../../../../agent/evals/', import.meta.url)
const backend = new URL('../backend/', evals)
const python = process.env.WEBVSP_EVAL_PYTHON ?? fileURLToPath(new URL('.venv/bin/python', backend))
const output = process.argv[2] ?? '/tmp/webvsp-platform-convergence.json'
const manifest = JSON.parse(await readFile(new URL('platform-cases.json', evals)))
const cases = Object.fromEntries(manifest.cases.map(c => [c.id, c]))
const required = cases.E2.analysis_checks.vspaero_sweep.sweep
const study = cases.E8.required_studies[0]
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox', '--disable-dev-shm-usage'] })
const report = { manifest: manifest.version }

try {
  const context = await browser.newContext({ serviceWorkers: 'block' })
  for (const pattern of ['**/api/agent3/**', '**/api/projects/**', '**/api/health', '**/api/agent/model', '**/api/artifacts/**']) {
    await context.route(pattern, route => route.abort())
  }
  await context.routeWebSocket('**/ws/host', ws => ws.close())
  const page = await context.newPage()
  await page.goto(origin + '/?python=1&viewport=off')
  await page.waitForFunction(() => crossOriginIsolated && window.__webvspIsolated && window.__webvspFileIO,
    null, { timeout: 90000 })
  const build = args => page.evaluate(async code => {
    const api = window.__webvspIsolated, base = await api.captureBlankDesignBase()
    const built = await api.runIsolatedPython({ bytes: base.bytes, name: 'wake-fixture' }, code, 'wake-fixture', {
      solver: false, max_solver_launches: 0, timeoutMs: 120000,
    })
    let binary = ''
    for (const byte of built.bytes) binary += String.fromCharCode(byte)
    return { b64: btoa(binary), ...JSON.parse(built.stdout.trim().split('\n').at(-1)) }
  }, conventionalFixture(args))
  const write = b64 => page.evaluate(async b64 => {
    const fs = window.__webvspFileIO
    return fs.read(await fs.put('convergence-fixture.vsp3', b64))
  }, b64)
  const sweep = (b64, n, alpha) => page.evaluate(async ({ b64, n, alpha }) => {
    const api = window.__webvspIsolated, bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0))
    const { snapshot_sha256, data, effective_inputs, solver_launches } = await api.runIsolatedNativeAnalysis(
      { bytes, name: 'wake-sweep' }, { analysis: 'vspaero_sweep', settings: { WakeNumIter: n }, conditions: alpha },
      { timeoutMs: 240000 })
    return { snapshot_sha256, data, effective_inputs, solver_launches }
  }, { b64, n, alpha })
  const alpha = { alpha_start_deg: required.AlphaStart, alpha_end_deg: required.AlphaEnd, alpha_points: required.AlphaNpts }
  const source = await build({ fin: true, wakeIterations: required.WakeNumIter })
  const saved = await write(source.b64)
  assert.equal(saved, source.b64)
  const measured = await sweep(saved, required.WakeNumIter, alpha)
  const rerun = await page.evaluate(rerunSavedSweep, { b64: saved, options: savedSweepOptions(measured) })
  assert.equal(createHash('sha256').update(Buffer.from(saved, 'base64')).digest('hex'), measured.snapshot_sha256)
  const residuals = measured.data.cases.map(row => row.log10_max_residual)
  assert.ok(residuals.length === alpha.alpha_points && residuals.every(
    value => Number.isFinite(value) && value <= cases.E2.exploratory_max_log10_residual))
  execFileSync(python, ['-c', 'import json, sys; from platform_metrics import _rerun_matches; assert _rerun_matches(*json.load(sys.stdin))'],
    { cwd: evals, input: JSON.stringify([measured, rerun]) })
  report.e2 = { source: measured, rerun }
  console.log('PASS E2 saved-byte replay', residuals)

  const baseline = await build()
  const [lower, upper] = study.sample_bounds[0]
  const budget = study.max_solver_launches
  const config = { ...study.configuration, snapshot_ref: 'fixture', metric: study.metric, objective: study.objective,
    variables: [{ parameter_ref: baseline.twist, lower, upper, points: budget }],
    max_evaluations: budget, max_log10_residual: study.exploratory_max_log10_residual }
  const code = execFileSync(python, ['-c', 'import sys; from app.agent3.design.study_tool import StudyInput, study_code; print(study_code(StudyInput.model_validate_json(sys.stdin.read())))'],
    { cwd: backend, input: JSON.stringify(config), encoding: 'utf8' })
  const result = await page.evaluate(async ({ b64, code, budget }) => {
    const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0))
    const run = await window.__webvspIsolated.runIsolatedPython({ bytes, name: 'grid-baseline' }, code, 'grid-replay', {
      solver: true, max_solver_launches: budget, timeoutMs: 300000,
    })
    let selected = ''
    for (const byte of run.bytes) selected += String.fromCharCode(byte)
    return { stdout: run.stdout, solver_launches: run.solver_launches, selected: btoa(selected) }
  }, { b64: baseline.b64, code, budget })
  const marker = 'WEBVSP_STUDY_REPORT='
  const row = result.stdout.split('\n').find(line => line.startsWith(marker))
  assert.ok(row, 'Missing native study report')
  const grid = JSON.parse(row.slice(marker.length))
  const selected = await reopenModel(context, origin, await write(result.selected))
  assert.equal(grid.converged, true, JSON.stringify(grid.failure))
  assert.equal(result.solver_launches, budget)
  assert.equal(grid.samples.length, budget)
  assert.equal(grid.rejected_samples.length, 0)
  for (const [i, sample] of grid.samples.entries()) {
    assert.ok(Math.abs(sample.x[0] - (lower + i * (upper - lower) / (budget - 1))) < 1e-8)
    assert.ok(Number.isFinite(sample.ld) && sample.cd > 0)
    assert.ok(Number.isFinite(sample.log10_max_residual) && sample.log10_max_residual <= config.max_log10_residual)
  }
  assert.equal(grid.best.ld, Math.max(...grid.samples.map(sample => sample.ld)))
  const twist = selected.geometries.find(g => g.name === 'Wing')?.native_parameters.find(p => p.id === baseline.twist)
  assert.ok(twist?.active && Math.abs(twist.value - grid.best.x[0]) < 1e-8, 'Selected native wing twist differs')
  report.e8 = { ...grid, configuration: config, solver_launches: result.solver_launches }
  console.log('PASS E8 native grid', result.solver_launches, 'solves; best twist and L/D', grid.best.x[0], grid.best.ld)

  if (process.env.WEBVSP_D0_WAKE_MATRIX === '1') {
    const models = [[source, 'E2', alpha]]
    const atAlpha = { alpha_start_deg: config.alpha_deg, alpha_end_deg: config.alpha_deg, alpha_points: 1 }
    for (const twist of [lower, 0, upper]) models.push([await build({ twist }), `E8 (${twist}°)`, atAlpha])
    report.matrix = []
    for (const n of [8, 16, 20, 25, 30, 40, 60]) for (const [{ b64 }, name, alpha] of models) {
      const start = performance.now()
      const run = await sweep(b64, n, alpha)
      const cases = run.data.cases.map(({ alpha_deg, wake_iteration, log10_max_residual }) =>
        ({ alpha_deg, wake_iteration, log10_max_residual }))
      const measurement = { name, n, elapsed_ms: Math.round(performance.now() - start), cases }
      report.matrix.push(measurement)
      console.log(JSON.stringify(measurement))
    }
  }
  if (process.env.WEBVSP_D0_STABILITY === '1') {
    const tailless = await page.evaluate(async code => {
      const api = window.__webvspIsolated, base = await api.captureBlankDesignBase()
      const built = await api.runIsolatedPython({ bytes: base.bytes, name: 'tailless' }, code, 'tailless', {
        solver: false, max_solver_launches: 0, timeoutMs: 120000,
      })
      let binary = ''
      for (const byte of built.bytes) binary += String.fromCharCode(byte)
      return { b64: btoa(binary) }
    }, taillessFixture())
    const stability = await page.evaluate(async b64 => {
      const api = window.__webvspIsolated
      api.disposeIsolatedEngines()
      try {
        const bytes = Uint8Array.from(atob(b64), c => c.charCodeAt(0))
        const { data } = await api.runIsolatedNativeAnalysis({ bytes, name: 'tailless' }, {
          analysis: 'vspaero_stability', stability_mode: '6dof',
          conditions: { alpha_start_deg: 2, alpha_end_deg: 2, alpha_points: 1 },
          settings: { WakeNumIter: 8, GeomSet: -1, ThinGeomSet: 3 },
        }, { timeoutMs: 300000 })
        return data
      } finally { api.disposeIsolatedEngines() }
    }, tailless.b64)
    const residuals = (stability.convergence || []).map(row => row.max_log10_residual)
    assert.ok(stability.stability?.length === 1, 'E5 stability did not return one row')
    assert.ok(residuals.length >= 7, `E5 stability returned ${residuals.length} perturbation histories`)
    const limit = cases.E5.exploratory_max_log10_residual
    assert.ok(residuals.every(value => Number.isFinite(value) && value <= limit),
      `E5 residuals exceed the declared exploratory screen ${limit}: ${residuals}`)
    report.e5 = { residuals, stability: stability.stability.length, exploratory_limit: limit,
      standard_converged: residuals.every(value => value <= -2) }
    console.log('PASS E5 tailless 7-perturbation stability', JSON.stringify(report.e5))
  }
  await writeFile(output, JSON.stringify(report, null, 2) + '\n')
} finally {
  await browser.close()
}
