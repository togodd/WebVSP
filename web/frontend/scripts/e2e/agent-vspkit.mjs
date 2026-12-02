// L0 integration: real isolated WASM/Pyodide, native readback and independent reopen.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { readFile, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { chromium } from 'playwright-core'
import { nativeReopen } from './agent-concept-native-reopen.mjs'
import { bemHeader, rerunSavedSweep, savedSweep, savedSweepOptions } from './agent-platform-sweep.mjs'
const origin = process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5197'
async function recipes(skill) {
  const source = await readFile(new URL(`../../../../agent/skills/${skill}/references/recipes.md`, import.meta.url), 'utf8')
  return [...source.matchAll(/^Recipe: (\w+)(?:\(action="\w+"\))?\n```json\n([\s\S]*?)\n```/gm)]
    .map(([, tool, json]) => ({ tool, args: JSON.parse(json) }))
}
const modeling = await recipes('openvsp-native-modeling')
const aerodynamic = await recipes('aero-stability-analysis')
const getRecipe = (list, tool) => {
  const recipe = list.find(item => item.tool === tool)
  assert.ok(recipe, `Missing ${tool} recipe`)
  return recipe.args
}
assert.ok(['127.0.0.1','localhost'].includes(new URL(origin).hostname))
assert.ok(process.env.WEBVSP_TEST_PROD === '1' || !['8090','8765'].includes(new URL(origin).port))
const browser = await chromium.launch({ executablePath:process.env.WEBVSP_TEST_CHROMIUM, args:['--no-sandbox', '--disable-dev-shm-usage'] })
try {
  const context = await browser.newContext({serviceWorkers:'block'})
  const page = await context.newPage()
  page.on('pageerror', e=>console.error('PAGE',String(e)))
  await page.goto(origin+'/?python=1&viewport=off')
  await page.waitForFunction(()=>!!window.__webvspIsolated&&!!window.__webvspFileIO,null,{timeout:90000})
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
  const recipe=await page.evaluate(async({design, python, inspection, save})=>{
    const api=window.__webvspIsolated, blank=await api.captureBlankDesignBase()
    const built=await api.buildIsolatedDesign({bytes:blank.bytes,name:design.label},design.operations,{timeoutMs:120000})
    const scripted=await api.runIsolatedPython({bytes:blank.bytes,name:'skill-python'},python.code,'skill-python',{
      max_solver_launches:python.max_solver_launches,solver:false,timeoutMs:120000,
    })
    const geometry=built.readback.find(row=>row.kind==='add_geometry')?.geometry_id
    const inspected=await api.inspectIsolatedDesign({bytes:built.bytes,name:design.label},{
      geometry_ids:inspection.geometry_ids.map(()=>geometry),include:['sets'],offset:0,limit:20})
    const fileIO=window.__webvspFileIO
    const encode=bytes=>{
      let text='';for(const b of bytes)text+=String.fromCharCode(b)
      return btoa(text)
    }
    const path=save.path.replace(/^\/work\//,'')
    const savedPath=await fileIO.put(path,encode(built.bytes))
    const saved=await fileIO.read(savedPath)
    return {readback:built.readback,geometry,sets:inspected.sets,shape:inspected.parts?.[0]?.geometry.type,
      scripted:scripted.stdout.trim(),saved,expected:encode(built.bytes)}
  },{design:getRecipe(modeling,'vsp_design'),python:getRecipe(modeling,'vsp_python'),
    inspection:getRecipe(modeling,'vsp_inspect'),save:getRecipe(modeling,'workspace')})
  assert.equal(recipe.shape,'Wing')
  assert.ok(recipe.readback.some(row=>row.kind==='set_parameter'&&row.parameters?.some(p=>p.name==='TotalSpan'&&Math.abs(p.actual-3)<1e-9)))
  assert.ok(Array.isArray(recipe.sets)&&recipe.sets[0].geometry_ids.includes(recipe.geometry),'candidate named sets are not readable')
  assert.ok(recipe.scripted,'Python recipe did not return a native geometry ID')
  assert.equal(recipe.saved,recipe.expected)
  console.log('PASS skill recipe parameters and candidate named sets')
  const b777 = (await readFile(new URL('./fixtures/Boeing_777-9x_ref.vsp3', import.meta.url))).toString('base64')
  const rescale=await page.evaluate(async({b64})=>{
    const api=window.__webvspIsolated, bytes=Uint8Array.from(atob(b64),c=>c.charCodeAt(0))
    const source={bytes,name:'b777'}
    const tree=await api.inspectIsolatedDesign(source,{include:['sets'],offset:0,limit:50})
    const geoms=[...tree.geometries]
    for(let offset=tree.next_offset;offset!=null;){
      const next=await api.inspectIsolatedDesign(source,{offset,limit:50})
      geoms.push(...next.geometries)
      offset=next.next_offset
    }
    let wing
    for(const geom of geoms.filter(item=>/wing/i.test(item.type))){
      const info=await api.inspectIsolatedDesign({bytes,name:'b777'},{geometry_id:geom.id,
        parameter_names:['TotalProjectedSpan','TotalArea','TotalChord','Root_Chord'],offset:0,limit:50})
      const value=name=>info.parameters?.find(p=>p.name===name)?.value
      const row={id:geom.id,span:value('TotalProjectedSpan'),area:value('TotalArea'),chord:value('TotalChord'),root:value('Root_Chord')}
      if(!wing||row.area>wing.area) wing=row
    }
    if(!(wing&&wing.span>0&&wing.area>0)) throw new Error('No usable native B777 wing')
    const built=await api.buildIsolatedDesign({bytes,name:'b777-rescale'},[{kind:'rescale_wing',
      target:{geometry_id:wing.id},projected_span:wing.span,area:wing.area*1.01}],{timeoutMs:240000})
    const after=await api.inspectIsolatedDesign({bytes:built.bytes,name:'b777-rescale'},
      {geometry_id:wing.id,include:['sets','children'],parameter_names:['TotalProjectedSpan','TotalArea','TotalChord','Root_Chord'],offset:0,limit:50})
    const value=name=>after.parameters?.find(p=>p.name===name)?.value
    const observedChildren=geoms.filter(geom=>geom.parent===wing.id).map(geom=>geom.id)
    return {before:wing,after:{span:value('TotalProjectedSpan'),area:value('TotalArea'),chord:value('TotalChord'),root:value('Root_Chord')},
      beforeSets:tree.sets,afterSets:after.sets,observedChildren,children:after.children}
  },{b64:b777})
  assert.ok(Math.abs(rescale.after.span-rescale.before.span)<1e-6,'Area-only rescale changed the projected span')
  assert.ok(Math.abs(rescale.after.area/rescale.before.area-1.01)<1e-5,'Area-only rescale did not reach the requested area')
  assert.ok(Math.abs(rescale.after.root/rescale.before.root-1.01)<1e-5,'Area-only rescale left the XSec_0 root chord behind')
  assert.ok(rescale.beforeSets[0].geometry_ids.includes(rescale.before.id))
  assert.deepEqual(rescale.afterSets,rescale.beforeSets)
  assert.deepEqual(rescale.children?.sort(),rescale.observedChildren.sort())
  console.log('PASS B777 area-only rescale, native sets and child IDs')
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
      return {...result,products:result.products.map(p=>({name:p.name,size:p.bytes.byteLength,
        ...(p.name.endsWith('.bem') ? {header: new TextDecoder().decode(p.bytes.slice(0,512))} : {})}))}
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
  const header=bemHeader(Buffer.from(bem.products.find(p=>p.name.endsWith('.bem')).header))
  assert.equal(header.blades,3)
  assert.equal(header.diameter,1.6)
  assert.ok(Math.abs(header.normal[2])===1 && header.normal[0]===0 && header.normal[1]===0)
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
  if(process.env.WEBVSP_NATIVE_EVAL_REPLAY==='1') {
    const withControl=await run('native_control_grid',{analysis:'vspaero_sweep',
      conditions:{alpha_start_deg:0,alpha_end_deg:2,alpha_points:2},
      flight_grid:{ beta_deg:[0,2], mach:[.1,.15], reynolds:[1e6,2e6],
        control:{group_index:0,deflection_deg:[-3,2]} }})
    const digest=withControl.snapshot_sha256
    assert.equal(savedSweep([
      {artifact:{id:'old',type:'native_analysis_json'},record:grid},
      {artifact:{id:'saved',type:'native_analysis_json'},record:withControl},
      {artifact:{id:'unrelated',type:'native_analysis_json'},record:{...withControl,snapshot_sha256:'other'}},
    ],digest).artifact.id,'saved')
    for (const [label,source] of [['cartesian',grid],['control',withControl]]) {
      const options=savedSweepOptions(source)
      assert.equal(options.conditions.alpha_points,2)
      assert.equal(source.data.cases?.length ?? source.data.runs.flatMap(item=>item.data.cases).length, label==='control' ? 32 : 16)
      const truth=await page.evaluate(rerunSavedSweep,{b64:setup.b64,options})
      assert.equal(truth.snapshot_sha256,source.snapshot_sha256)
      assert.equal(truth.solver_launches,label==='control' ? 2 : 1)
      reports.push({label:'eval_replay_'+label,source,truth})
      console.log('PASS independent native replay',label)
    }
  }
  const stab=await run('stability',{analysis:'vspaero_stability',conditions:{alpha_start_deg:2,alpha_end_deg:2,alpha_points:1}})
  assert.ok(stab.data.stability.length && stab.data.convergence.length)
  if(process.env.WEBVSP_TEST_SKILL_RECIPES==='1') {
    const [sweep, pitch]=aerodynamic.filter(item=>item.tool==='vsp_analyze').map(item=>item.args.options)
    const sweepReceipt=await run('skill_sweep',sweep)
    assert.equal(sweepReceipt.data.cases.length,sweep.conditions.alpha_points)
    const pitchReceipt=await run('skill_pitch',pitch)
    assert.equal(pitchReceipt.data.stability.length,pitch.conditions.alpha_points)
    const backend=fileURLToPath(new URL('../../../../agent/backend/',import.meta.url))
    const config=getRecipe(aerodynamic,'vsp_trim')
    const code=execFileSync(process.env.WEBVSP_EVAL_PYTHON||`${backend}.venv/bin/python`,['-c',
      'import sys; from app.agent3.design.study_tool import TrimInput, study_code; print(study_code(TrimInput.model_validate_json(sys.stdin.read())))',
    ],{cwd:backend,input:JSON.stringify(config),encoding:'utf8'})
    const result=await page.evaluate(async({b64,code,budget})=>{
      const api=window.__webvspIsolated
      const bytes=Uint8Array.from(atob(b64),c=>c.charCodeAt(0))
      const output=await api.runIsolatedPython({bytes,name:'skill-trim'},code,'skill-trim',{
        max_solver_launches:budget,solver:true,timeoutMs:300000,
      })
      return {stdout:output.stdout,solver_launches:output.solver_launches}
    },{b64:setup.b64,code,budget:config.max_evaluations})
    const receipt=JSON.parse(result.stdout.split('\n').find(line=>line.startsWith('WEBVSP_STUDY_REPORT=')).split('=').slice(1).join('='))
    assert.ok(result.solver_launches>0 && result.solver_launches<=config.max_evaluations)
    assert.ok(receipt.native_trim?.iterations?.length,JSON.stringify(receipt.native_trim))
    assert.ok(receipt.converged ? Object.values(receipt.residuals).every(value=>Math.abs(value)<=config.tolerance) : receipt.failure?.message)
    reports.push({label:'skill_trim',...receipt,solver_launches:result.solver_launches})
    console.log('PASS native skill trim receipt',receipt.converged ? 'trim verified within recipe tolerance' : 'bounded failure reported')
  }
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
