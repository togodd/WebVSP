import { describe,it,expect } from 'vitest'
import { engineeringPlots } from './engineeringPlots'
import { engineeringMetrics } from './engineeringMetrics'
import { analysisProducts } from './analysisViews'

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
 it('presents coarse-but-finite metrics with an explicit grade and rejects diverged data',()=>{
  expect(engineeringMetrics({analysis:'vspaero_sweep',data:{cases:[{alpha_deg:2,cl:.3,log10_max_residual:-.5}]}})).toEqual([])
  const coarse=engineeringMetrics({analysis:'vspaero_sweep',data:{cases:[{alpha_deg:2,cl:.3,log10_max_residual:-1}]}})
  expect(coarse).toHaveLength(1)
  expect(JSON.parse(coarse[0].context).convergence).toBe('coarse')
  const receipt={analysis:'vspaero_sweep',data:{reference:{sref:1},cases:[{alpha_deg:2,cl:.3,log10_max_residual:-3}]}}
  const a=engineeringMetrics(receipt),b=engineeringMetrics({...receipt,effective_inputs:{Mach:.5}})
  expect(a).toHaveLength(1)
  expect(a[0].context).not.toEqual(b[0].context)
 })
 it('consumes every batch digest instead of looking for a top-level data field',()=>{
  const payload={batch:[
   {analysis:'vspaero_sweep',digest:{analysis:'vspaero_sweep',cases:[{alpha_deg:2,cl:.3,cd:.02,cmy:-.01,log10_max_residual:-4,mach:.1}],
    spanwise:{section_count:1},products:[{artifact_ref:'adb',name:'uav.adb'}]}},
   {analysis:'comp_mass',digest:{analysis:'comp_mass',totals:{wet_area:4},mass_properties:{mass_kg:2}},products:[]},
  ]}
  expect(engineeringPlots(payload).map(p=>p.id)).toEqual(['lift','drag','moment'])
  const keys=engineeringMetrics(payload).map(m=>m.key)
  expect(keys).toContain('vspaero_sweep · cl @ α=2 β=0 M=0.1')
  expect(keys).toContain('comp_mass · mass (kg)')
  expect(keys).toContain('comp_mass · wet_area (native^2)')
  expect(analysisProducts(payload)).toEqual([{artifact_ref:'adb',name:'uav.adb'}])
 })
 it('reads flat stability digest rows',()=>{
  const metrics=engineeringMetrics({batch:[{analysis:'vspaero_stability',digest:{analysis:'vspaero_stability',
   rows:[{alpha_deg:2,beta_deg:0,CL_alpha:.5,CMy_alpha:-.1,Cl_beta:-.05,Cn_beta:.08,X_np:1.2}]}}]})
  expect(metrics.map(m=>m.key)).toEqual(expect.arrayContaining(['vspaero_stability · CL_alpha','vspaero_stability · CMy_alpha','vspaero_stability · X_np']))
 })
 it('names baseline and candidate curves instead of duplicating anonymous series',()=>{
  const record={analysis:'vspaero_sweep',data:{cases:[{alpha_deg:2,cl:.3,cd:.02,cmy:-.01,log10_max_residual:-3,mach:.1}],
    spanwise_loads:[{fields:{FC_AoA_:[2],VortexSheet:[1,1],Yavg:[0,1],cl:[.1,.2]}}]}}
  const plots=engineeringPlots({batch:[{...record,delivery_role:'base'},{...record,delivery_role:'candidate'}]})
  expect(plots.find(p=>p.id==='lift')?.series.map(s=>s.label)).toEqual(expect.arrayContaining([
    expect.stringContaining('Base'),expect.stringContaining('Candidate')]))
  expect(plots.find(p=>p.id==='spanwise')?.series.map(s=>s.label)).toEqual(expect.arrayContaining([
    expect.stringContaining('Base'),expect.stringContaining('Candidate')]))
  expect(plots.flatMap(p=>p.series.map(s=>s.label)).some(label => /Candidate · Candidate/.test(label))).toBe(false)
 })
})
