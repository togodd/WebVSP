import type { ModelQueries } from './model'

/** Native reflected hinge orientation reverses its signed pitch response. */
export async function configureControlMixing(model: ModelQueries, subsurface: string,
  mode: 'symmetric' | 'antisymmetric' | 'custom', custom?: number[]) {
  const groups = await model.api<string[]>('GetControlSurfaceGroupIDVec', 'V0')
  const receipts = []
  for (const group of groups) {
    const rows = (await model.containerParms(group)).filter(row => row.name.startsWith(`Surf_${subsurface}_`) && row.name.endsWith('_Gain'))
    if (!rows.length) continue
    const indexed = rows.map(row => ({ row, copy: Number(row.name.slice(`Surf_${subsurface}_`.length, -5)) })).sort((a,b) => a.copy - b.copy)
    if (indexed.some(({ copy }, index) => copy !== index)) throw new Error('Control copies must be contiguous native indices')
    if (mode !== 'custom' && indexed.length > 2) throw new Error('Multi-plane control symmetry requires explicit custom gains')
    if (mode === 'custom' && (!custom || custom.length !== indexed.length || !custom.every(Number.isFinite))) throw new Error('Custom gains must match every native control copy')
    const gains = []
    for (const { row, copy } of indexed) {
      const gain = mode === 'custom' ? custom![copy] : mode === 'symmetric' && copy === 1 ? -1 : 1
      await model.call('liveParmSetUpdate', row.id, '', gain)
      const actual = await model.getParm(row.id)
      if (actual.value === null || Math.abs(actual.value - gain) > 1e-9) throw new Error('Native control gain readback mismatch')
      gains.push({ parameter_ref: row.id, name: row.name, copy, gain: actual.value })
    }
    receipts.push({ group_id: group, gains })
  }
  if (!receipts.length) throw new Error('New control surface was not bound to a native group')
  return receipts
}
