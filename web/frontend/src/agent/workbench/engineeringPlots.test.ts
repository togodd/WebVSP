import { describe,it,expect } from 'vitest'
import { engineeringPlots } from './engineeringPlots'
import { engineeringMetrics } from './engineeringMetrics'

describe('engineering receipt charts',()=>{
 it('splits flight conditions and native sheets instead of joining unrelated surfaces',()=>{
  const plots=engineeringPlots({data:{cases:[{alpha_deg:0,cl:0,cd:.01,cmy:0,mach:.1},{alpha_deg:2,cl:.2,cd:.02,cmy:-.01,mach:.1},{alpha_deg:2,cl:.1,cd:.03,cmy:0,mach:.5}],
   spanwise_loads:[{fields:{FC_AoA_:[2],VortexSheet:[1,2,1],Yavg:[0,0,1],cl:[.1,.3,.2]}}]}})
  expect(plots.map(p=>p.id)).toEqual(['lift','drag','moment','spanwise'])
  expect(plots[0].series).toHaveLength(2)
  expect(plots[3].series.map(s=>s.points.length)).toEqual([2,1])
 })
 it('uses explicit mission masses and drops absent or nonfinite values',()=>{
  const plot=engineeringPlots({segments:[],empty_mass_kg:50,battery_mass_kg:20,fuel_burn_kg:NaN})[0]
  expect(plot.bars).toBe(true)
  expect(plot.series.map(s=>s.points[0].y)).toEqual([50,20])
  expect(engineeringPlots({data:{cases:[{alpha_deg:NaN,cl:1}]}})).toEqual([])
 })
 it('never presents unconverged metrics as comparable evidence',()=>{
  expect(engineeringMetrics({analysis:'vspaero_sweep',data:{cases:[{alpha_deg:2,cl:.3,log10_max_residual:-1}]}})).toEqual([])
  const receipt={analysis:'vspaero_sweep',data:{reference:{sref:1},cases:[{alpha_deg:2,cl:.3,log10_max_residual:-3}]}}
  const a=engineeringMetrics(receipt),b=engineeringMetrics({...receipt,effective_inputs:{Mach:.5}})
  expect(a).toHaveLength(1)
  expect(a[0].context).not.toEqual(b[0].context)
 })
})
