import type { IsolatedEngine } from './engine'
import type { IsolatedStabilityResult, IsolatedSweepResult, SweepRequest } from './types'
import { BASE, finite, near, sha256 } from './utils'

export async function solverProducts(engine: IsolatedEngine): Promise<NonNullable<IsolatedSweepResult['products']>> {
  const products: NonNullable<IsolatedSweepResult['products']> = []
  let total = 0
  for (const suffix of ['.lod','.adb','.adb.cases','.polar','.stab','.aerocenter.stab','.adjoint.stab','.pstab','.qstab','.rstab','.trim']) {
    let bytes: Uint8Array<ArrayBuffer>
    try { bytes = new Uint8Array(engine.fs.readFile(BASE + suffix)) } catch { continue }
    if (!bytes.byteLength) continue
    total += bytes.byteLength
    if (total > 32 * 1024 * 1024) throw new Error('Solver viewer products exceed 32 MiB')
    products.push({ name: `case${suffix}`, bytes, sha256: await sha256(bytes) })
  }
  return products
}

export async function readStability(engine: IsolatedEngine, request: SweepRequest & Required<Pick<SweepRequest, 'conditions'>>, digest: string,
  root: string, meshSha256: string, sweep: Record<string, string | number>, geometry: Record<string, string | number>): Promise<IsolatedStabilityResult> {
  const mode = request.stability_mode ?? '6dof'
  const flag = { '6dof': '-stab', pitch: '-acstab', adjoint: '-adjoint', roll_rate: '-pstab', pitch_rate: '-qstab', yaw_rate: '-rstab' }[mode]
  if (!engine.launch?.args.includes(flag)) throw new Error('The native solver did not run stability mode')
  const setContext = `GeomSet=${geometry.GeomSet}, ThinGeomSet=${geometry.ThinGeomSet}`
  const setup = (name: string) => {
    const lines = engine.launch!.setup.split('\n').filter(line => line.startsWith(`${name} = `))
    const value = Number(lines[0]?.slice(name.length + 3))
    if (lines.length !== 1 || !finite(value)) throw new Error(`Missing scalar stability setup ${name}`)
    return value
  }
  // -acstab solves each requested alpha plus a one-degree perturbation and
  // writes one aerodynamic-center block per alpha. Match those blocks back by
  // the perturbed alpha instead of assuming a single alpha case.
  const centers: Array<{ alpha: number; center: number[] }> = []
  if (mode === 'pitch') {
    const text = engine.fs.readFile(BASE + '.aerocenter.stab', { encoding: 'utf8' })
    for (const block of text.split(/\*{20,}/)) {
      const center = /Aerodynamic Center is at:\s*\(\s*([^,]+),\s*([^,]+),\s*([^)]+)\)/.exec(block)
      if (!center) continue
      const alpha = /AoA_\s+(-?\d+(?:\.\d+)?)\s+deg/.exec(block)
      const values = center.slice(1).map(Number)
      if (!alpha || !values.every(finite)) throw new Error('Invalid native aerodynamic center block')
      centers.push({ alpha: Number(alpha[1]), center: values })
    }
    if (centers.length !== request.conditions.alpha_points)
      throw new Error(`Expected ${request.conditions.alpha_points} native aerodynamic centers, found ${centers.length}`)
  }
  const { value: ids } = await engine.call<{ value: string[] }>('liveResultValues', root, 'ResultsVec')
  const stability: IsolatedStabilityResult['stability'] = []
  const convergence: IsolatedStabilityResult['convergence'] = []
  for (const id of ids) {
    const name = await engine.call<string>('liveResultName', id)
    if (name === 'VSPAERO_History') {
      const { value } = await engine.call<{ value: number[] }>('liveResultValues', id, 'log10( MaxResidual )')
      if (!value.length || !value.every(finite)) throw new Error(`Missing finite stability convergence history (${setContext})`)
      convergence.push({ history_id: id, max_log10_residual: value[value.length - 1] })
    }
    if (name !== 'VSPAERO_Stab') continue
    const names = await engine.call<string[]>('liveResultNames', id)
    const fields: Record<string, unknown> = {}
    for (const name of names) fields[name] = (await engine.call<{ value: unknown }>('liveResultValues', id, name)).value
    const scalar = (name: string) => {
      const values = fields[name]
      if (!Array.isArray(values) || values.length !== 1 || !finite(values[0]))
        throw new Error(`Missing finite native stability field ${name} (${setContext})`)
      return values[0]
    }
    for (const name of ['FC_AoA_','FC_Beta_','FC_Mach_','FC_Sref_','FC_Bref_','FC_Cref_']) scalar(name)
    const mach = scalar('FC_Mach_'), expectedMach = setup('Mach')
    if (!near(scalar('FC_Beta_'), setup('Beta'), 2e-5) ||
        !(near(mach, expectedMach, 1e-6) || expectedMach < .001 && near(mach, .001, 1e-6)) ||
        !near(scalar('FC_Sref_'), setup('Sref'), 1e-6) || scalar('FC_Sref_') <= 0 ||
        !near(scalar('FC_Bref_'), setup('Bref'), 1e-6) || !near(scalar('FC_Cref_'), setup('Cref'), 1e-6)) throw new Error('Stability flow/reference readback differs from native setup')
    if ((mode === '6dof' || mode === 'adjoint') && !names.some(name => /^CM[lmnxyz].*_(?:Alpha|Beta|p|q|r)$/i.test(name))) throw new Error('Native stability result contains no moment derivatives')
    if (mode === 'pitch') {
      const alpha = Number((fields.FC_AoA_ as number[])[0])
      const matches = centers.filter(item => near(item.alpha, alpha, 2e-5))
      if (matches.length !== 1) throw new Error('Native aerodynamic center has missing or duplicate alpha coverage')
      fields.AerodynamicCenter = matches[0].center
      // CalculateAerodynamicCenter writes its header after the +1 degree
      // perturbation solve. Keep that native header and identify the base case.
      fields.requested_alpha_deg = alpha - 1
      fields.alpha_perturbation_deg = 1
    }
    if (!['6dof', 'adjoint', 'pitch'].includes(mode) && !names.some(name => /CM|Cl|Cm|Cn/.test(name) && name !== 'FC_Cref_')) throw new Error('Missing native rate stability coefficients')
    fields.mode = mode
    stability.push({ id, fields })
  }
  if (stability.length !== request.conditions.alpha_points) throw new Error('Stability result does not cover every requested alpha')
  stability.sort((a, b) => Number((a.fields.FC_AoA_ as number[])[0]) - Number((b.fields.FC_AoA_ as number[])[0]))
  for (const [i, row] of stability.entries()) {
    const alpha = request.conditions.alpha_start_deg + (request.conditions.alpha_points === 1 ? 0 : i * (request.conditions.alpha_end_deg - request.conditions.alpha_start_deg) / (request.conditions.alpha_points - 1))
    const headerAlpha = alpha + (mode === 'pitch' ? 1 : 0)
    if (!near((row.fields.FC_AoA_ as number[])[0], headerAlpha, 2e-5)) throw new Error('Stability alpha coverage mismatch')
  }
  return { snapshot_sha256: digest, native_analysis: 'VSPAEROSweep', stability, convergence, geometry_inputs: geometry, sweep_inputs: sweep,
    solver: { exitCode: 0, args: engine.launch.args, setup: engine.launch.setup, version: engine.version, meshSha256 },
    products: await solverProducts(engine) }
}
