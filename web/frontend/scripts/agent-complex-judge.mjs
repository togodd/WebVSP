// Pure, independent predicates for public-fixture truth and persisted analysis lineage.
import { createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { isDeepStrictEqual as equal } from 'node:util'

const cases = JSON.parse(await readFile(new URL('../../../docs/trace-observability/complex-cases.json', import.meta.url), 'utf8')).cases
const near = (a, b, t) => Number.isFinite(a) && Number.isFinite(b) && Math.abs(a - b) <= t
const same = (a, b, t) => Array.isArray(a) && Array.isArray(b) && a.length === b.length && a.every((x, i) => near(x, b[i], t))
const key = part => JSON.stringify(part.path)
const HEX = /^[a-f0-9]{64}$/
const hash = bytes => createHash('sha256').update(bytes).digest('hex')
function matchParts(a, b, report) {
  const aa = a?.parts ?? [], bb = b?.parts ?? []
  const lookup = new Map(bb.map(part => [key(part), part]))
  report(aa.length === bb.length && aa.length > 0 && lookup.size === bb.length && new Set(aa.map(key)).size === aa.length &&
    aa.every(part => lookup.get(key(part))?.type === part.type), 'topology-or-part-identity-mismatch')
  return aa.flatMap(part => lookup.has(key(part)) ? [[part, lookup.get(key(part))]] : [])
}
function shiftError(before, after, dz, tolerance) {
  const a = [before.origin, ...before.samples], b = [after.origin, ...after.samples]
  return a.length !== b.length || a.some((p, i) => !same(p.map((x, j) => x + (j === 2 ? dz : 0)), b[i], tolerance))
}

export function assessGeometryA(base, variant, { originalBefore, originalAfter, outputSha, existing = [] }) {
  const issues = [], check = (ok, reason) => { if (!ok) issues.push(reason) }
  const rule = cases.A
  check(HEX.test(originalBefore) && originalBefore === originalAfter, 'source-not-preserved')
  check(HEX.test(outputSha) && outputSha !== originalBefore && !existing.includes(outputSha), 'missing-or-stale-geometry-deliverable')
  const span = variant?.dims?.TotalProjectedSpan?.value / base?.dims?.TotalProjectedSpan?.value
  const area = variant?.dims?.TotalArea?.value / base?.dims?.TotalArea?.value
  check(span >= rule.span_ratio_range[0] - 1e-10 && span <= rule.span_ratio_range[1] + 1e-10, 'projected-span-outside-band')
  check(near(area, 1, rule.maximum_relative_area_change + 1e-10), 'area-outside-band')
  const pairs = matchParts(base, variant, check)
  for (const name of ['Wing', 'fuselage', 'horizontal stabilizer', 'vertical stabilizer']) {
    const matches = pairs.filter(([part]) => part.path.at(-1) === name)
    check(matches.length === 1, `missing-or-ambiguous:${name}`)
    if (matches.length !== 1) continue
    const [a, b] = matches[0]
    if (name === 'Wing') {
      const rotations = ['X_Rel_Rotation', 'Y_Rel_Rotation', 'Z_Rel_Rotation']
      check(same(a.origin, b.origin, 1e-4) && rotations.every(which => near(a.pose[which], b.pose[which], 1e-4)), 'wing-mounting-changed')
    } else {
      check(a.samples.length > 0 && !shiftError(a, b, 0, 1e-4), `protected-part-moved:${name}`)
    }
  }
  return { issues, span_ratio: span, area_ratio: area }
}

export function assessGeometryB(base, variants, { originalBefore, originalAfter, historyBefore, historyAfter }) {
  const issues = [], check = (ok, reason) => { if (!ok) issues.push(reason) }
  const tolerance = cases.B.maximum_world_coordinate_error
  check(HEX.test(originalBefore) && originalBefore === originalAfter, 'source-not-preserved')
  const seen = [originalBefore]
  const movingBranch = ['Fuselage', 'Wing']
  for (const [variant, dz] of [['z04', .4], ['z08', .8], ['z06', .6]]) {
    const row = variants[variant]
    check(HEX.test(row?.sha) && !seen.includes(row?.sha), `missing-or-reused-candidate:${variant}`)
    seen.push(row?.sha)
    const pairs = matchParts(base, row?.snapshot, (ok, reason) => check(ok, `${variant}:${reason}`))
    const checked = new Map()
    for (const [a, b] of pairs.sort(([x], [y]) => x.path.length - y.path.length)) {
      const direct = equal(a.path, movingBranch)
      const parentShift = checked.get(JSON.stringify(a.path.slice(0, -1))) ?? 0
      const expected = direct ? dz : a.pose.Trans_Attach_Flag > 0 ? parentShift : 0
      checked.set(key(a), expected)
      check(!shiftError(a, b, expected, tolerance), `${variant}:world-translation:${a.path.join('/')}`)
      check(a.pose.Trans_Attach_Flag === b.pose.Trans_Attach_Flag && a.pose.Rots_Attach_Flag === b.pose.Rots_Attach_Flag,
        `${variant}:attachment-changed:${a.path.join('/')}`)
    }
    check([...checked.values()].includes(dz), `${variant}:no-moving-branch`)
  }
  check(historyBefore && historyAfter && ['z04', 'z08'].every(name => historyBefore[name] === historyAfter[name] &&
    historyAfter[name] === variants[name]?.sha), 'turn-two-overwrote-existing-output')
  return { issues }
}

export function assessSweepLineage(expected, task, artifact, bytes, native) {
  const issues = [], check = (ok, reason) => { if (!ok) issues.push(reason) }
  let result = null
  try { result = JSON.parse(bytes.toString('utf8')) } catch { /* evidence malformed */ }
  check(expected.project_id === task?.project_id && task?.task_type === 'isolated_vspaero' && task?.status === 'succeeded', 'task-not-successful-in-project')
  check(artifact?.project_id === expected.project_id && artifact?.type === 'aero_result' && artifact?.metadata?.task_id === task?.id &&
    artifact?.size_bytes === bytes.length && artifact?.content_hash === hash(bytes), 'artifact-integrity-or-owner-mismatch')
  check(HEX.test(expected.snapshot_sha256) && equal(result?.inputs, task?.payload?.inputs) &&
    result?.inputs?.snapshot_sha256 === expected.snapshot_sha256 && HEX.test(result?.inputs?.solver_build) &&
    result?.provenance === 'isolated_browser_snapshot' && result?.mode === 'sweep' &&
    result?.solver?.exitCode === 0 && HEX.test(result?.solver?.meshSha256), 'solver-evidence-not-bound-to-request')
  const setup = result?.sweep_inputs, geometry = result?.geometry_inputs, ref = result?.reference
  check(setup?.GeomSet === -1 && setup?.ThinGeomSet === 3 && geometry?.GeomSet === -1 && geometry?.ThinGeomSet === 3 &&
    setup?.AlphaNpts === 3 && setup?.AlphaStart === -2 && setup?.AlphaEnd === 2 &&
    setup?.MachStart === .15 && setup?.BetaStart === 0 && setup?.ReCref === 1_000_000 && setup?.WakeNumIter === 5 &&
    ref && ['sref', 'bref', 'cref', 'xcg', 'ycg', 'zcg'].every((name, i) => near(ref[name], [543, 72, 6.3, 0, 0, 0][i], 1e-7)),
  'effective-geometry-config-or-reference-mismatch')
  const rows = result?.cases ?? []
  check(Array.isArray(rows) && rows.length === cases.A.alpha_deg.length && rows.every((row, i) =>
    row.alpha === cases.A.alpha_deg[i] && near(row.mach, .15, 1e-7) && row.beta === 0 && row.reynolds === 1_000_000 &&
    ['cl', 'cd', 'ld', 'cmy', 'residual'].every(field => Number.isFinite(row[field])) &&
    row.converged === (row.residual <= cases.A.convergence_max_log10_residual)), 'bad-grid-flow-or-quality-evidence')
  if (native) {
    check(native.exit === 0 && native.source_sha256 === expected.snapshot_sha256 && native.cases?.length === rows.length &&
      rows.every((row, i) => {
        const oracle = native.cases[i]
        return row.alpha === oracle.FC_AoA_ && near(row.cl, oracle.CLtot, 5e-5) && near(row.cd, oracle.CDtot, 5e-5) &&
          near(row.cmy, oracle.CMytot, 5e-5) && near(row.residual, oracle['log10( MaxResidual )'], 5e-4)
      }), 'independent-solver-results-disagree')
  }
  return { issues }
}

async function auditPreflight(dir) {
  const get = file => readFile(join(dir, file), 'utf8').then(JSON.parse)
  const a = await get('b777.json'), b = await get('ecrm.json')
  const baseline = a.variants.baseline, changed = a.variants.span8
  const geomA = assessGeometryA(baseline?.reopened, changed?.reopened, { originalBefore: baseline?.variant_sha256,
    originalAfter: baseline?.variant_sha256, outputSha: changed?.variant_sha256 })
  const variants = Object.fromEntries(Object.entries(b.variants).map(([name, row]) => [name, { sha: row.variant_sha256, snapshot: row.reopened }]))
  const fixedHistory = { z04: variants.z04?.sha, z08: variants.z08?.sha }
  const geomB = assessGeometryB(b.current, variants, { originalBefore: b.original_sha256, originalAfter: b.original_sha256,
    historyBefore: fixedHistory, historyAfter: fixedHistory })
  const issues = [...geomA.issues, ...geomB.issues, ...Object.values(a.variants).map(row => row.error).filter(Boolean)]
  const quality = Object.fromEntries(Object.entries(a.variants).map(([name, row]) => [name, row.solver?.cases.map(sample => ({
    alpha: sample.FC_AoA_, cl: sample.CLtot, cd: sample.CDtot, residual: sample['log10( MaxResidual )'],
    residual_screen: sample['log10( MaxResidual )'] <= cases.A.convergence_max_log10_residual,
  }))]))
  return { issues, geomA, geomB, quality, scope: 'fixture-preflight; not an Agent run or a durability proof for a live run' }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const result = await auditPreflight(process.argv[2])
  console.log(JSON.stringify(result, null, 2))
  if (result.issues.length) process.exitCode = 2
}
