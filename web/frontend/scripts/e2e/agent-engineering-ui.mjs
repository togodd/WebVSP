// Real native snapshots/results through the approval and ADB UI; disposable artifact routes.
import assert from 'node:assert/strict'
import { readFile,writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'
const origin=process.env.WEBVSP_TEST_PAGE??'http://127.0.0.1:5197'
const url=new URL(origin)
assert.ok(['localhost','127.0.0.1'].includes(url.hostname)&&!['8090','8765'].includes(url.port))
const studies=JSON.parse(await readFile(process.env.WEBVSP_STUDIES??'/tmp/webvsp-p1-cached-studies.json','utf8'))
const browser=await chromium.launch({executablePath:process.env.WEBVSP_TEST_CHROMIUM,args:['--no-sandbox','--enable-unsafe-swiftshader']})
try{
 const page=await browser.newPage()
 await page.goto(origin+'/?python=1')
 await page.waitForFunction(()=>!!window.__webvspIsolated)
 const fixture=await page.evaluate(async b64=>{
  const api=window.__webvspIsolated,base=Uint8Array.from(atob(b64),c=>c.charCodeAt(0))
  const changed=await api.runIsolatedPython({bytes:base,name:'base'},`
import openvsp as vsp
wing=vsp.FindGeomsWithName('Wing')[0]
p=vsp.FindParm(wing,'Sweep','XSec_1')
vsp.SetParmValUpdate(p,vsp.GetParmVal(p)+5)
`,'ui-test')
  const snapshot={bytes:changed.bytes,name:'candidate'}
  const options={analysis:'vspaero_sweep',conditions:{alpha_start_deg:7,alpha_end_deg:11,alpha_points:3},settings:{WakeNumIter:40,GeomSet:-1,ThinGeomSet:0}}
  const baseline=await api.runIsolatedNativeAnalysis({bytes:base,name:'base'},options)
  const result=await api.runIsolatedNativeAnalysis(snapshot,options)
  const encode=bytes=>{let s='';for(const b of bytes)s+=String.fromCharCode(b);return btoa(s)}
  const hash=async bytes=>Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)),b=>b.toString(16).padStart(2,'0')).join('')
  return {base:encode(base),candidate:encode(changed.bytes),baseHash:await hash(base),candidateHash:await hash(changed.bytes),
   baseline:{...baseline,products:[]},
   evidence:{...result,products:result.products.map((p,i)=>({artifact_ref:'product-'+i,name:p.name}))},
   products:result.products.map((p,i)=>({id:'product-'+i,name:p.name,base64:encode(p.bytes)}))}
 },studies.native_model_base64)
 const prefix='/api/projects/ui-test/artifacts'
 const metadata={id:'candidate',project_id:'ui-test',type:'design_candidate_vsp3',content_hash:fixture.candidateHash,metadata:{base_ref:'base'}}
 await page.route('**/api/projects/ui-test/artifacts**',async route=>{
  const path=new URL(route.request().url()).pathname
  if(path===prefix+'/candidate')return route.fulfill({json:metadata})
  if(path===prefix)return route.fulfill({json:[['base-result',fixture.baseHash],['candidate-result',fixture.candidateHash]].map(([id,hash])=>({id,type:'native_analysis_json',metadata:{snapshot_sha256:hash,analysis:'vspaero_sweep'}}))})
  if(path===prefix+'/base-result/raw')return route.fulfill({json:fixture.baseline})
  if(path===prefix+'/candidate-result/raw')return route.fulfill({json:fixture.evidence})
  const id=path.slice(prefix.length+1).split('/')[0]
  const data=id==='base'?fixture.base:id==='candidate'?fixture.candidate:fixture.products.find(p=>p.id===id)?.base64
  assert.ok(data,'Unexpected artifact request '+path)
  return route.fulfill({body:Buffer.from(data,'base64'),contentType:'application/octet-stream'})
 })
 await page.evaluate(async evidence=>{
  const {default:React}=await import('/node_modules/.vite/deps/react.js')
  const {default:{createRoot}}=await import('/node_modules/.vite/deps/react-dom_client.js')
  const {CandidateApproval}=await import('/src/agent/workbench/CandidateApproval.tsx')
  const {DesignSummary}=await import('/src/agent/workbench/DesignSummary.tsx')
  const root=document.createElement('div');root.id='engineering-ui-check';document.body.append(root)
  createRoot(root).render(React.createElement('section',{},
   React.createElement(CandidateApproval,{projectId:'ui-test',candidateRef:'candidate'}),
   React.createElement(DesignSummary,{projectId:'ui-test',data:{...evidence,candidate_ref:'candidate'}})))
 },fixture.evidence)
 const ui=page.locator('#engineering-ui-check')
 await ui.locator('summary').click({timeout:90000})
 await ui.getByAltText('Candidate engineering views').waitFor({timeout:90000})
 assert.equal(await ui.getByRole('alert').count(),0)
 assert.ok(await ui.getByRole('row').count()>10,'Native metric diff rows missing')
 for(const label of ['CL–α','CD–CL','Cm–α','Cl(y)']){
  await ui.getByRole('tab',{name:label,exact:true}).click()
  assert.equal(await ui.getByRole('tabpanel').getAttribute('aria-label'),label)
 }
 await ui.getByRole('button',{name:/3D Cp \/ wake/}).first().click()
 await page.waitForFunction(async()=>{
  const {useViewer}=await import('/src/viewer/store.ts');const v=useViewer.getState()
  return v.open&&(v.adb!==null||v.error!==null)
 })
 const viewer=await page.evaluate(async()=>{
  const {useViewer}=await import('/src/viewer/store.ts');const v=useViewer.getState()
  return {open:v.open,error:v.error,cases:v.cases.length,adb:!!v.adb,polar:!!v.polar}
 })
 assert.equal(viewer.error,null);assert.ok(viewer.adb&&viewer.cases>0&&viewer.polar)
 // A durable card previews the actual frozen candidate in the main viewport.
 const before = await page.evaluate(()=>window.__webvspEngine.request('GET','/model'))
 await ui.getByRole('button',{name:/Compare in 3D viewport|在 3D 视口对比/}).click()
 const banner = page.getByTestId('candidate-banner')
 await banner.waitFor({timeout:90000})
 for (const name of [/^Current$|^当前$/, /^Candidate$|^候选$/, /^Overlay$|^叠加$/]) {
  const button=banner.getByRole('button',{name});await button.click();assert.equal(await button.getAttribute('aria-pressed'),'true')
 }
 const after = await page.evaluate(()=>window.__webvspEngine.request('GET','/model'))
 assert.equal(after.rev,before.rev);assert.deepEqual(after.geoms,before.geoms)
 await page.evaluate(()=>import('/src/viewer/store.ts').then(({useViewer})=>useViewer.getState().close()))
 // Opening remains a separate user-confirmed action; it reaches the real workspace.
 page.once('dialog', dialog=>dialog.accept())
 await banner.getByTestId('candidate-open').click()
 await page.waitForFunction(async()=>{const {useCandidateView}=await import('/src/agent/candidateView.ts');return useCandidateView.getState().opened})
 const selected = await page.evaluate(async()=>{
  const {useStore}=await import('/src/store.ts');await useStore.getState().loadTree()
  const id=useStore.getState().tree.geoms.find(g=>g.type==='Wing').id
  useStore.getState().select(id)
  return id
 })
 await page.waitForFunction(async id=>{const {useStore}=await import('/src/store.ts');return useStore.getState().selectedId===id},selected)
 const context = await page.evaluate(async()=>{const {captureBrowserContext}=await import('/src/agent/workbench/browserContext.ts');return captureBrowserContext()})
 assert.ok(context.active_selection.some(g=>g.id===selected))
 await ui.screenshot({path:'/tmp/webvsp-m3-approval-ui.png'})
 await writeFile('/tmp/webvsp-m3-ui.json',JSON.stringify({approval_views:2,plot_tabs:4,viewer,
  viewport_modes:3,preview_no_mutation:true,confirmed_open:true,selection_context:context,
  snapshot_sha256:fixture.candidateHash,scope:'Real native model/solver products, actual UI fetch and ADB parser, disposable artifact routes; no production data.'},null,2))
 console.log('Native approval overlay, four plot tabs and ADB viewer passed')
}finally{await browser.close()}
