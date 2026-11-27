// Exercise the compiled production bridge and real WASM, without calling an LLM.
import assert from 'node:assert/strict'
import { writeFileSync } from 'node:fs'
import { chromium } from 'playwright-core'
const browser = await chromium.launch({executablePath: process.env.WEBVSP_TEST_CHROMIUM ?? '/home/togo/.cache/ms-playwright/chromium-1255/chrome-linux64/chrome',args:['--no-sandbox','--enable-unsafe-swiftshader']})
try {
 const page=await browser.newPage(); page.setDefaultTimeout(90000)
 await page.addInitScript(()=>localStorage.setItem('webvsp.agent.project','scope-test'))
 let bindResolve; const bound=new Promise(r=>bindResolve=r)
 await page.routeWebSocket('**/ws/host',socket=>{
  let serial=0; const pending=new Map()
  socket.onMessage(message=>{
   const m=JSON.parse(String(message))
   if(m.type==='hello') {socket.send(JSON.stringify({type:'welcome'})); bindResolve((api,args={})=>new Promise((resolve,reject)=>{
    const id=`scope-${++serial}`;const timer=setTimeout(()=>{pending.delete(id);reject(Error('timeout '+api))},90000)
    pending.set(id,reply=>{clearTimeout(timer);reply.ok?resolve(reply.value):reject(Error(reply.error))})
    socket.send(JSON.stringify({id,api:'engineering_design_'+api,args:{...args,__target:{session_id:m.session_id,project_id:'scope-test',run_id:'run_1234567890abcdef'}}}))
   }))} else if(m.id&&pending.has(m.id)) {const fn=pending.get(m.id);pending.delete(m.id);fn(m)}
  })
 })
 await page.goto(process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5194/');await page.waitForSelector('.topbar[data-ready="1"]');await page.getByTestId('agent-open').click()
 const call=await bound
 async function checked(api,args){const r=await call(api,args);assert.notEqual(r.ok,false,JSON.stringify(r));return r}
 const base=await checked('blank_base',{})
 const set=(name,value,extra={})=>({kind:'set_parameter',target:{ref:'wing'},parameter:{name},value,...extra})
 // User's failure: unscoped panel parameters used to stop at Taper, then Sweep.
 const ops=[{kind:'add_geometry',ref:'wing',type:'WING',name:'ScopeWing'},set('TotalSpan',3),set('Root_Chord',0.4),set('Tip_Chord',0.2),set('Taper',0.5),set('Sweep',12),set('Dihedral',3)]
 const model=await checked('candidate_create',{...base,operations:ops})
 const inferred=model.readback.filter(r=>r.section_resolution==='single_wing_panel')
 assert.equal(inferred.length,5)
 assert.ok(inferred.every(r=>r.resolved_section.surface_index===0&&r.resolved_section.section_index===1))
 // Reproduce the user's unscoped values and XSec_0 alias separately from the
 // self-consistent example: resolution must succeed even if VSP recomputes Taper.
 const userOps=[{kind:'add_geometry',ref:'wing',type:'WING',name:'UserWing'},set('TotalSpan',2.5),set('TotalArea',1.6),set('Taper',0.06),set('Sweep',55),set('Dihedral',0)]
 const userBuild=await checked('candidate_create',{...base,operations:userOps})
 const aliasOps=[{kind:'add_geometry',ref:'wing',type:'WING',name:'AliasWing'},set('Taper',0.06,{parameter:{name:'Taper',group:'XSec_0'}}),set('Sweep',55),set('Dihedral',0)]
 const aliasBuild=await checked('candidate_create',{...base,operations:aliasOps})
 assert.equal(aliasBuild.readback[1].resolved_section.section_index,0)
 assert.equal(aliasBuild.readback[2].resolved_section.section_index,1)
 const body={ref:'body'}
 const fullOps=[{kind:'add_geometry',ref:'body',type:'FUSELAGE',name:'Fuselage'},
  {kind:'set_parameter',target:body,parameter:{name:'Length'},value:2.2},
  ...[0,4].map(section_index=>({kind:'set_section_shape',target:body,section:{surface_index:0,section_index},shape:2})),
  ...[[0,0.03,0.03],[1,0.2,0.22],[2,0.244,0.26],[3,0.16,0.18],[4,0.02,0.02]].flatMap(([section_index,w,h])=>[
   {kind:'set_parameter',target:body,section:{surface_index:0,section_index},parameter:{name:'Ellipse_Width',group:'XSecCurve'},value:w},
   {kind:'set_parameter',target:body,section:{surface_index:0,section_index},parameter:{name:'Ellipse_Height',group:'XSecCurve'},value:h}]),
  ...userOps.map(op=>op.kind==='add_geometry'?{...op,parent:body}:op),
  {kind:'set_parameter',target:{ref:'wing'},parameter:{name:'X_Rel_Location'},value:0.75},
  ...[0,1].map(section_index=>({kind:'set_airfoil',target:{ref:'wing'},section:{surface_index:0,section_index},naca4:'0012'})),
  {kind:'add_geometry',ref:'right',type:'WING',name:'Winglet_R',parent:body},
  {kind:'add_geometry',ref:'left',type:'WING',name:'Winglet_L',parent:body}]
 const full=await checked('candidate_create',{...base,operations:fullOps})
 assert.equal(full.geometry_count,4)
 assert.equal(full.readback.length,fullOps.length)
 // Generic translated, rotated and non-mirrored geometry: bbox must read surface 0
 // in WORLD axes. The former (b='0',value=1) swapped the arguments and failed here.
 const boxOps=[{kind:'add_geometry',ref:'wing',type:'WING',name:'RotatedFixture'},
  set('Span',0.4),set('Root_Chord',0.3),set('Tip_Chord',0.15),
  set('Sym_Planar_Flag',0),set('X_Rel_Rotation',90),set('Sweep',0),
  set('X_Rel_Location',4),set('Y_Rel_Location',3),set('Z_Rel_Location',2)]
 const boxed=await checked('candidate_create',{...base,operations:boxOps})
 const boxId=boxed.readback[0].geometry_id
 const batchBox=await checked('candidate_inspect',{...boxed,query:{geometry_ids:[boxId],offset:0,limit:20}})
 assert.equal(batchBox.parts[0].bbox_missing,undefined)
 const bounds=batchBox.parts[0].bbox
 assert.ok(bounds.min[0]>3.9&&bounds.max[0]<4.5,JSON.stringify(bounds))
 assert.ok(bounds.min[1]>2.9&&bounds.max[1]<3.1,JSON.stringify(bounds))
 assert.ok(Math.abs(bounds.min[2]-2)<0.02&&Math.abs(bounds.max[2]-2.4)<0.02,JSON.stringify(bounds))
 const singleBox=await checked('candidate_inspect',{...boxed,query:{geometry_id:boxId,include:['bbox'],offset:0,limit:20}})
 assert.deepEqual(singleBox.bbox,bounds)
 const conflict=await call('candidate_create',{...boxed,operations:[{...set('Sweep_Location',1),target:{geometry_id:boxId}}]})
 assert.equal(conflict.ok,false)
 assert.match(conflict.message,/PARAMETER_CONSTRAINT.*Sec_Sweep_Location/)
 const distinct=await checked('candidate_create',{...boxed,operations:[{...set('Sweep_Location',0),target:{geometry_id:boxId}}]})
 assert.equal(distinct.readback[0].parameters[0].actual,0)
 console.log('PASS WORLD bbox for rotated non-mirrored surface 0, batch/single consistent, not-equal conflict diagnosed')
 const id=model.readback[0].geometry_id
 const read=await checked('candidate_inspect',{...model,query:{geometry_id:id,section:{surface_index:0,section_index:1},parameter_names:['Root_Chord','Tip_Chord','Taper','Sweep','Dihedral'],offset:0,limit:32}})
 for(const [name,value] of Object.entries({Root_Chord:0.4,Tip_Chord:0.2,Taper:0.5,Sweep:12,Dihedral:3})) assert.ok(read.parameters.some(p=>p.name===name&&Math.abs(p.value-value)<1e-8),name)
 const edit=await checked('candidate_create',{...model,operations:[{...set('Sweep',18),target:{name:'ScopeWing'}}]})
 assert.equal(edit.readback[0].section_resolution,'single_wing_panel')
 // Root airfoil is station 0, independent of the ghost panel's chord semantics.
 const foil=await checked('candidate_create',{...model,operations:[{kind:'set_airfoil',target:{geometry_id:id},section:{surface_index:0,section_index:0},naca4:'2412'}]})
 const foilRead=await checked('candidate_inspect',{...foil,query:{geometry_id:id,section:{surface_index:0,section_index:0},parameter_names:['Camber','ThickChord'],offset:0,limit:32}})
 assert.equal(foil.readback[0].section_id,foilRead.section_id)
 assert.ok(foilRead.parameters.some(p=>p.name==='Camber'&&Math.abs(p.value-0.02)<1e-9))
 // Multi-panel wings must not silently select the first panel; report all ambiguities.
 const multi=await checked('candidate_create',{...model,operations:[{kind:'add_section',target:{geometry_id:id},index:1,shape:7}]})
 const bad=await call('candidate_create',{...multi,operations:[{...set('Taper',0.6),target:{geometry_id:id}},{...set('Sweep',8),target:{geometry_id:id}},{...set('Dihedral',2),target:{geometry_id:id}}]})
 assert.equal(bad.ok,false)
 assert.match(bad.message,/Parameter selection errors \(3\)/)
 for(const name of ['Taper','Sweep','Dihedral'])assert.ok(bad.message.includes(name),bad.message)
 const explicit=await checked('candidate_create',{...multi,operations:[{...set('Sweep',8,{section:{surface_index:0,section_index:1}}),target:{geometry_id:id}}]})
 assert.equal(explicit.readback[0].section_resolution,'explicit')
 writeFileSync(process.env.WEBVSP_TEST_RECEIPTS ?? '/tmp/wing-parameter-receipts.json',JSON.stringify({operations:ops,readback:model.readback,userOperations:userOps,userReadback:userBuild.readback,aliasReadback:aliasBuild.readback,fullOperations:fullOps,fullReadback:full.readback,inspection:read,edited:edit.readback,rootAirfoil:foil.readback,multiError:bad,explicit:explicit.readback},null,2))
 console.log('PASS compiled bridge + real WASM: unscoped single-panel inputs, edit by name, root airfoil preserved, multi-panel aggregate errors and explicit selection')
} finally {await browser.close()}
