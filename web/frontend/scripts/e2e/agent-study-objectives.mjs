import assert from 'node:assert/strict'
import { readFile,writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'
const origin=process.env.WEBVSP_TEST_PAGE??'http://127.0.0.1:5197'
const url=new URL(origin)
assert.ok(['localhost','127.0.0.1'].includes(url.hostname)&&!['8090','8765'].includes(url.port))
const scripts=JSON.parse(await readFile('/tmp/webvsp-objective-scripts.json','utf8'))
const browser=await chromium.launch({executablePath:process.env.WEBVSP_TEST_CHROMIUM,args:['--no-sandbox']})
try {
 const page=await browser.newPage()
 await page.goto(origin+'/?python=1')
 await page.waitForFunction(()=>!!window.__webvspIsolated)
 const reports=await page.evaluate(async scripts=>{
  const api=window.__webvspIsolated,blank=await api.captureBlankDesignBase()
  const source=await api.runIsolatedPython({bytes:blank.bytes,name:'blank'},`
import openvsp as vsp,json
wing=vsp.AddGeom('WING','')
vsp.SetDriverGroup(wing,1,vsp.SPAN_WSECT_DRIVER,vsp.ROOTC_WSECT_DRIVER,vsp.TIPC_WSECT_DRIVER)
for name,value in {'Span':4.,'Root_Chord':1.,'Tip_Chord':1.,'Sweep':0.}.items():
 vsp.SetParmValUpdate(vsp.FindParm(wing,name,'XSec_1'),value)
vsp.SetParmValUpdate(vsp.FindParm(wing,'Tess_W','Shape'),41)
vsp.SetParmValUpdate(vsp.FindParm(wing,'SectTess_U','XSec_1'),31)
print(json.dumps({'__WING__':wing,**{key:vsp.FindParm(wing,name,'XSec_1') for key,name in [('__SPAN__','Span'),('__CHORD__','Root_Chord'),('__SWEEP__','Sweep')]}}))
`,'objective-fixture')
  const ids=JSON.parse(source.stdout.trim()),reports={}
  for(const [name,code] of Object.entries(scripts)) {
   const resolved=Object.entries(ids).reduce((s,[key,value])=>s.replaceAll(key,value),code)
   const result=await api.runIsolatedPython({bytes:source.bytes,name:'wing'},resolved,'objectives',{solver:true,timeoutMs:290000})
   const line=result.stdout.split('\n').find(s=>s.startsWith('WEBVSP_STUDY_REPORT='))
   if(!line)throw new Error(name+': '+result.stdout)
   reports[name]={...JSON.parse(line.slice('WEBVSP_STUDY_REPORT='.length)),solver_launches:result.solver_launches}
  }
  api.disposeIsolatedEngines();return reports
 },scripts)
 assert.ok(Math.abs(reports.geometry.best.TotalArea-10)<.001)
 assert.equal(reports.geometry.solver_launches,0)
 assert.ok(reports.constrained.best.TotalArea>=9.999&&reports.constrained.best.TotalSpan>=8.999)
 assert.equal(reports.constrained.solver_launches,0)
 assert.equal(reports.static_margin.samples.length,6)
 assert.equal(reports.static_margin.geometry_preparations,3)
 assert.ok(Number.isFinite(reports.static_margin.best.static_margin))
 await writeFile('/tmp/webvsp-objective-report.json',JSON.stringify(reports,null,2))
 console.log('Native geometry, constrained optimization and static-margin objectives passed')
}finally{await browser.close()}
