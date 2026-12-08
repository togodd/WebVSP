import type { NativeAnalysisOptions } from './types'

type Inputs = NonNullable<NativeAnalysisOptions['inputs']>

/** SetDefaults/Execute contract in ParasiteDragFullAnalysis (AnalysisMgr.cpp). */
export async function nativeInputOverrides(
  options: NativeAnalysisOptions,
  names: string[],
  inputType: (name: string) => Promise<number>,
): Promise<Inputs> {
  const result: Inputs = { ...options.inputs }
  if (options.settings && Object.keys(options.settings).length && options.analysis !== 'parasite_drag') {
    throw new Error(`${options.analysis} does not accept options.settings; use typed options.inputs`)
  }
  for (const [name, value] of Object.entries(options.settings ?? {})) {
    if (!names.includes(name)) throw new Error(`Unknown native setting ${name} for ${options.analysis}`)
    const kind = await inputType(name)
    if (kind !== 1 && kind !== 2 || !Number.isFinite(value) || kind === 1 && !Number.isSafeInteger(value)) {
      throw new Error(`Invalid numeric native setting ${name}`)
    }
    const binding = { type: kind === 1 ? 'int' as const : 'double' as const, values: [value] }
    const previous = result[name]
    if (previous && (previous.type !== binding.type || previous.values.length !== 1 || previous.values[0] !== value)) {
      throw new Error(`Conflicting settings/inputs for ${name}`)
    }
    result[name] = binding
  }
  if (options.analysis !== 'parasite_drag') return result
  const scalar = (key: string) => result[key]?.values[0]
  const set = (key: string, value: number, type: 'int' | 'double' = 'int') => {
    result[key] = { type, values: [value] }
  }
  const has = (key: string) => result[key] !== undefined
  // Atmosphere enums: 0/1 standard; 2 P/rho; 3 P/T; 4 rho/T; 5 Re/length.
  let mode = scalar('FreestreamPropChoice')
  if (mode === undefined && ['Vinf', 'Altitude', 'Mach', 'Re_L', 'Density', 'Temperature', 'Pressure', 'AltLengthUnit'].some(has)) {
    if (has('Re_L')) mode = 5
    else if (has('Pressure') && has('Density')) mode = 2
    else if (has('Pressure') && has('Temperature')) mode = 3
    else if (has('Density') && has('Temperature')) mode = 4
    else mode = 0
    set('FreestreamPropChoice', mode as number)
  }
  if (mode === undefined && ['DynaVisc', 'KineVisc', 'DeltaTemp'].some(has)) {
    throw new Error('Specify FreestreamPropChoice for viscosity or temperature deviation settings')
  }
  if (mode !== undefined) {
    if (typeof mode !== 'number' || !Number.isInteger(mode) || mode < 0 || mode > 5) throw new Error('Invalid FreestreamPropChoice (0..5)')
    const required: Record<number, string[]> = { 2: ['Pressure', 'Density'], 3: ['Pressure', 'Temperature'], 4: ['Density', 'Temperature'], 5: ['Re_L', 'Mach'] }
    for (const name of required[mode] ?? []) {
      if (!has(name)) throw new Error(`FreestreamPropChoice=${mode} requires explicit ${name}`)
    }
    const inactive = mode === 5 ? ['Vinf', 'Altitude', 'Density', 'Temperature', 'Pressure', 'DynaVisc']
      : mode < 2 ? ['Re_L', 'Density', 'Temperature', 'Pressure', 'DynaVisc']
        : ['Altitude', 'Re_L', ...['Density', 'Temperature', 'Pressure'].filter(key => !required[mode].includes(key))]
    for (const name of inactive) if (has(name)) throw new Error(`${name} is inactive in FreestreamPropChoice=${mode}; select a matching freestream mode`)
    if ((mode === 0 || mode === 1) && scalar('AltLengthUnit') === 1 && !has('Altitude')) {
      throw new Error("Explicit AltLengthUnit=1 in ISA mode requires Altitude (in meters) to avoid OpenVSP's 20,000 default")
    }
    if (mode !== 5 && has('Mach')) {
      if (has('Vinf') || has('VelocityUnit') && scalar('VelocityUnit') !== 6) throw new Error('Specify Vinf with VelocityUnit, or Mach alone; Mach is derived from Vinf in atmospheric modes')
      set('Vinf', scalar('Mach') as number, 'double')
      set('VelocityUnit', 6)
      delete result.Mach
    }
  }
  return result
}

export function verifyNativeInputs(overrides: Inputs, actual: Record<string, unknown>) {
  for (const [name, binding] of Object.entries(overrides)) {
    const values = actual[name]
    if (!Array.isArray(values) || values.length !== binding.values.length || values.some((value, i) =>
      typeof value === 'number' && typeof binding.values[i] === 'number'
        ? !Number.isFinite(value) || Math.abs(value - (binding.values[i] as number)) > 1e-8 * Math.max(1, Math.abs(value))
        : value !== binding.values[i])) throw new Error(`Native input did not read back: ${name}`)
  }
}

export function verifyParasiteFlow(overrides: Inputs, fields: { name: string; value: unknown }[], requestedMach?: number) {
  const native = Object.fromEntries(fields.map(field => [field.name, field.value]))
  const mapping = { Altitude: 'FC_Alt', Vinf: 'FC_Vinf', Sref: 'FC_Sref', Mach: 'FC_Mach', Re_L: 'Re_L', FreestreamPropChoice: 'FreestreamPropChoice' }
  const requested: Inputs = {}, actual: Record<string, unknown> = {}
  for (const [name, field] of Object.entries(mapping)) {
    if (!overrides[name]) continue
    if (name === 'Vinf' && requestedMach !== undefined) continue
    requested[name] = overrides[name]
    actual[name] = native[field]
  }
  if (requestedMach !== undefined && !requested.Mach) {
    requested.Mach = { type: 'double', values: [requestedMach] }
    actual.Mach = native.FC_Mach
  }
  verifyNativeInputs(requested, actual)
}
