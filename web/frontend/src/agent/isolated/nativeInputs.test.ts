import { expect, it } from 'vitest'
import { nativeInputOverrides, verifyNativeInputs, verifyParasiteFlow } from './nativeInputs'

const types = { Vinf: 2, Altitude: 2, LengthUnit: 1, VelocityUnit: 1, AltLengthUnit: 1, Sref: 2, RefFlag: 1, Mach: 2, Re_L: 2, FreestreamPropChoice: 1 }
const normalize = (settings: Record<string, number>) => nativeInputOverrides(
  { analysis: 'parasite_drag', settings }, Object.keys(types), async key => types[key as keyof typeof types])

it('maps SI atmosphere settings to correctly typed native inputs', async () => {
  const result = await normalize({ Vinf: 18, Altitude: 200, LengthUnit: 2, VelocityUnit: 1, AltLengthUnit: 1, Sref: 1.5, RefFlag: 0 })
  expect(result.Altitude).toEqual({ type: 'double', values: [200] })
  expect(result.LengthUnit).toEqual({ type: 'int', values: [2] })
  expect(result.FreestreamPropChoice.values).toEqual([0])
  expect(() => verifyNativeInputs(result, Object.fromEntries(Object.entries(result).map(([key, value]) => [key, value.values])))).not.toThrow()
  expect(() => verifyNativeInputs(result, { Altitude: [20000] })).toThrow(/read back/)
  const nativeFields = Object.entries({ FC_Alt: [200], FC_Vinf: [18], FC_Sref: [1.5], FreestreamPropChoice: [0] }).map(([name, value]) => ({ name, value }))
  expect(() => verifyParasiteFlow(result, nativeFields)).not.toThrow()
  nativeFields[0].value = [20000]
  expect(() => verifyParasiteFlow(result, nativeFields)).toThrow(/Altitude/)
})

it('handles explicit Reynolds/Mach mode and Mach-only atmospheric input', async () => {
  const manual = await normalize({ Re_L: 600000, Mach: .05 })
  expect(manual.FreestreamPropChoice.values).toEqual([5])
  const mach = await normalize({ Mach: .05, Altitude: 200 })
  expect(mach.Vinf.values).toEqual([.05])
  expect(mach.VelocityUnit.values).toEqual([6])
  expect(mach.Mach).toBeUndefined()
})

it('rejects unknown, conflicting, inactive and wrongly typed settings', async () => {
  await expect(normalize({ Unknown: 1 })).rejects.toThrow(/Unknown/)
  await expect(normalize({ LengthUnit: 2.5 })).rejects.toThrow(/Invalid/)
  await expect(normalize({ Re_L: 600000, Mach: .05, Altitude: 200 })).rejects.toThrow(/inactive/)
  await expect(normalize({ Vinf: 18, Mach: .05 })).rejects.toThrow(/Specify Vinf/)
  await expect(nativeInputOverrides({ analysis: 'parasite_drag', settings: { Sref: 2 }, inputs: { Sref: { type: 'double', values: [1] } } }, ['Sref'], async () => 2)).rejects.toThrow(/Conflicting/)
  await expect(nativeInputOverrides({ analysis: 'wave_drag', settings: { Mach: .5 } }, [], async () => 2)).rejects.toThrow(/does not accept/)
})
