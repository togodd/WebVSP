// L0 integration: real isolated WASM/Pyodide, native readback and independent reopen.
import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'
import { nativeReopen } from './agent-concept-native-reopen.mjs'
const origin = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5197'
assert.ok(['127.0.0.1','localhost'].includes(new URL(origin).hostname))
assert.ok(process.env.WEBVSP_TEST_PROD === '1' || !['8090','8765'].includes(new URL(origin).port))
const browser = await chromium.launch({ executablePath:process.env.WEBVSP_TEST_CHROMIUM, args:['--no-sandbox'] })
try {
  const context = await browser.newContext({serviceWorkers:'block'})
  const page = await context.newPage()
  page.on('pageerror', e=>console.error('PAGE',String(e)))
  await page.goto(origin+'/?python=1&viewport=off')
  await page.waitForFunction(()=>!!window.__webvspIsolated,null,{timeout:90000})
  const setup = await page.evaluate(async()=>{
    const api=window.__webvspIsolated, blank=await api.captureBlankDesignBase()
    const built=await api.runIsolatedPython({bytes:blank.bytes,name:'native-sdk'},`
import json, math
assert callable(vk.help)
wing=vk.add_wing('Wing',4,2.2,taper=.5,sweep_le_deg=15)
tail=vk.add_wing('Tail',1.5,.4,x=2.0,airfoil='0012')
body=vk.add_fuselage('Body',3.0,.25,.3)
assert len(vsp._find_geom_parms(wing['geom_id'], '')) > 100
assert len(vsp.GetGeomSet(0)) == 3
vk.set_mass_props(wing['geom_id'],mass_kg=5,cg=(.2,0,0))
vk.set_mass_props(tail['geom_id'],mass_kg=1,cg=(.1,0,0))
vk.set_mass_props(body['geom_id'],mass_kg=4,cg=(1,0,0))
vk.add_control_surface(tail['geom_id'],'Elevator',.15,.85,.25,mode='pitch')
vsp.SetSetName(3,'Lifting surfaces')
for geom in [wing,tail]: vsp.SetSetFlag(geom['geom_id'],3,True)
vk.configure_vspaero(mode='vlm',ThinGeomSet=3,MachStart=.1,ReCref=1e6,Vinf=30.,Rho=1.225,Sref=2.2,bref=4.,cref=.6,Xcg=.45,RefFlag=0,WakeNumIter=8)
print(json.dumps({'wing':wing['geom_id'],'tail':tail['geom_id'],'body':body['geom_id']}))
`,'native-test',{max_solver_launches:0,solver:false,timeoutMs:120000})
    let text='';for(const b of built.bytes)text+=String.fromCharCode(b)
    return {b64:btoa(text),sha:built.snapshotSha256,ids:JSON.parse(built.stdout.trim().split('\n').at(-1)),summary:built.model_summary}
  })
  console.log('PASS native SDK construction/discovery/sets/mass/controls')
  const advanced=await page.evaluate(async({b64,ids})=>{
    const api=window.__webvspIsolated,bytes=Uint8Array.from(atob(b64),c=>c.charCodeAt(0))
    const built=await api.buildIsolatedDesign({bytes,name:'advanced'},[
      {kind:'set_driver_group',target:{geometry_id:ids.wing},section_index:1,drivers:[1,5,6]},
      {kind:'rescale_wing',target:{geometry_id:ids.wing},projected_span:5},
      {kind:'add_geometry_analysis',primary:{geometry_id:ids.wing},secondary:{geometry_id:ids.body}},
      {kind:'add_fea_struct',target:{geometry_id:ids.wing},surface_index:0,skin:true},
      {kind:'add_fea_part',target:{geometry_id:ids.wing},structure_index:0,part_type:1},
      {kind:'set_airfoil',target:{geometry_id:ids.wing},section:{surface_index:0,section_index:1},profile:{family:'naca4_modified',camber:.02,camber_location:.4,thickness_ratio:.12,thickness_location:.3,leading_edge_radius_index:6}},
      {kind:'set_airfoil',target:{geometry_id:ids.wing},section:{surface_index:0,section_index:0},profile:{family:'coordinates',data:'Native check\n1 0\n.75 .04\n.5 .06\n.25 .04\n0 0\n.25 -.04\n.5 -.06\n.75 -.04\n1 0\n'}},
    ],{timeoutMs:120000})
    let text='';for(const b of built.bytes)text+=String.fromCharCode(b)
    return {b64:btoa(text),readback:built.readback}
  },setup)
  assert.equal(advanced.readback.length,7)
  const tab=await context.newPage()
  await tab.route('**/__native_check__',r=>r.fulfill({body:'<!doctype html>',contentType:'text/html',headers:{'Cross-Origin-Opener-Policy':'same-origin','Cross-Origin-Embedder-Policy':'require-corp'}}))
  await tab.goto(origin+'/__native_check__')
  const reopened=await tab.evaluate(nativeReopen,advanced.b64)
  await tab.close()
  const wing=reopened.geometries.find(g=>g.id===setup.ids.wing)
  assert.ok(Math.abs(wing.parameters.find(p=>p.name==='TotalArea').value-2.2)<1e-6)
  console.log('PASS advanced declarative operations and native file reopen')
  const reports=[]
  const run=async (label,options,source=setup.b64)=>{
    const r=await page.evaluate(async({b64,options})=>{
      const api=window.__webvspIsolated
      const result=await api.runIsolatedNativeAnalysis({bytes:Uint8Array.from(atob(b64),c=>c.charCodeAt(0)),name:'native-check'},options,{timeoutMs:240000})
      return {...result,products:result.products.map(p=>({name:p.name,size:p.bytes.byteLength}))}
    },{b64:source,options})
    reports.push({label,...r})
    await writeFile(process.env.WEBVSP_NATIVE_REPORT??'/tmp/webvsp-native-platform.json',JSON.stringify({setup,advanced,reopened,reports},null,2))
    console.log('PASS',label,'launches',r.solver_launches,'products',r.products.length)
    return r
  }
  await run('comp_mass',{analysis:'comp_mass',mass:{length_unit:'m',mass_mode:'stored',stored_mass_unit:'kg',geom_set:0}})
  for(const analysis of ['planar_slice','projection','surface_patches']) await run(analysis,{analysis})
  await run('geometry_check',{analysis:'geometry_check'},advanced.b64)
  for(const export_format of ['svg','stl']) await run('export_'+export_format,{analysis:'export_cad',export_format})
  const prop = await page.evaluate(async()=>{
    const api=window.__webvspIsolated,blank=await api.captureBlankDesignBase()
    const r=await api.runIsolatedPython({bytes:blank.bytes,name:'prop'},"p=vk.add_prop('Lift',1.6,blades=3,normal='z'); print(p['geom_id'])",'native-prop-test',{solver:false,max_solver_launches:0})
    let text='';for(const b of r.bytes)text+=String.fromCharCode(b)
    return {b64:btoa(text),id:r.stdout.trim()}
  })
  const bem=await run('blade_element',{analysis:'blade_element',inputs:{PropID:{type:'string',values:[prop.id]},ExportBEMFlag:{type:'int',values:[1]},BEMFileName:{type:'string',values:['/work/native-test.bem']}}},prop.b64)
  assert.ok(bem.products.some(p=>p.name.endsWith('.bem') && p.size>0))
  const disk=await page.evaluate(async({b64,id})=>{
    const r=await window.__webvspIsolated.buildIsolatedDesign({bytes:Uint8Array.from(atob(b64),c=>c.charCodeAt(0)),name:'actuator'},[{kind:'configure_actuator_disk',target:{geometry_id:id},diameter:1.6,rpm:3000,ct:.1,cp:.05}])
    return r.readback
  },prop)
  assert.equal(disk[0].details.RotorCT,.1)
  console.log('PASS native BEM export and actuator disk readback')
  const grid=await run('native_cartesian_grid',{analysis:'vspaero_sweep',conditions:{alpha_start_deg:0,alpha_end_deg:2,alpha_points:2},flight_grid:{beta_deg:[0,2],mach:[.1,.15],reynolds:[1e6,2e6]}})
  assert.equal(grid.solver_launches,1)
  assert.equal(grid.data.cases.length,16)
  assert.equal(grid.data.cases.filter(c=>c.force_recalculated).length,8)
  const stab=await run('stability',{analysis:'vspaero_stability',conditions:{alpha_start_deg:2,alpha_end_deg:2,alpha_points:1}})
  assert.ok(stab.data.stability.length && stab.data.convergence.length)
  if(process.env.WEBVSP_NATIVE_ALL_MODES==='1') {
    for(const stability_mode of ['pitch','adjoint']) await run('stability_'+stability_mode,{analysis:'vspaero_stability',stability_mode,conditions:{alpha_start_deg:2,alpha_end_deg:2,alpha_points:1}})
    // Rate modes run 128 native time steps. Use a deliberately coarse wing to
    // validate the bridge/output contract; this fixture is no accuracy study.
    const rateSource=await page.evaluate(async()=>{
      const api=window.__webvspIsolated,blank=await api.captureBlankDesignBase()
      const r=await api.runIsolatedPython({bytes:blank.bytes,name:'rate-contract'},`
w=vk.add_wing('Rate contract wing',4,2.2,airfoil='0012')['geom_id']
vsp.SetParmVal(w,'Tess_W','Shape',9)
for p in vsp.GetGeomParmIDs(w):
    if vsp.GetParmName(p)=='SectTess_U': vsp.SetParmVal(p,4)
vk.configure_vspaero(mode='vlm',ThinGeomSet=0,MachStart=.1,ReCref=1e6,Vinf=30.,Rho=1.225,Sref=2.2,bref=4.,cref=.6,RefFlag=0,WakeNumIter=3)
`,'rate-contract',{solver:false,max_solver_launches:0})
      let text='';for(const b of r.bytes)text+=String.fromCharCode(b)
      return btoa(text)
    })
    for(const stability_mode of ['roll_rate','pitch_rate','yaw_rate']) await run('stability_'+stability_mode,{analysis:'vspaero_stability',stability_mode,settings:{NumWakeNodes:8},conditions:{alpha_start_deg:2,alpha_end_deg:2,alpha_points:1}},rateSource)
  }
  if(process.env.WEBVSP_NATIVE_TRIM_CODE){
    const code=await readFile(process.env.WEBVSP_NATIVE_TRIM_CODE,'utf8')
    const trim=await page.evaluate(async({b64,code})=>{
      const r=await window.__webvspIsolated.runIsolatedPython({bytes:Uint8Array.from(atob(b64),c=>c.charCodeAt(0)),name:'trim'},code,'native-trim-test',{max_solver_launches:10,solver:true,timeoutMs:300000})
      return {stdout:r.stdout,solver_launches:r.solver_launches}
    },{b64:setup.b64,code})
    reports.push({label:'trim',...trim})
    assert.ok(trim.stdout.includes('"converged": true'))
    assert.ok(trim.solver_launches<=10)
    console.log('PASS native trim and independent residual solve',trim.solver_launches)
  }
  await writeFile(process.env.WEBVSP_NATIVE_REPORT??'/tmp/webvsp-native-platform.json',JSON.stringify({setup,advanced,reopened,reports},null,2))
} finally {await browser.close()}
