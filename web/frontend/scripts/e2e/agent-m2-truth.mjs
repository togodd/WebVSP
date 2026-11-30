import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'
const origin=process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5197'
const url=new URL(origin)
assert.ok(['localhost','127.0.0.1'].includes(url.hostname)&&!['8090','8765'].includes(url.port))
let code=await readFile(new URL('../../../../agent/evals/m2_truth_recipe.py',import.meta.url),'utf8')
const waveOnly=process.env.WEBVSP_TRUTH_WAVE_ONLY==='1'
if(waveOnly)code=code.slice(0,code.indexOf('records={}'))+'records={}\n'+code.slice(code.indexOf("vsp.ClearVSPModel()\nbody="))
const browser=await chromium.launch({executablePath:process.env.WEBVSP_TEST_CHROMIUM,args:['--no-sandbox','--enable-unsafe-swiftshader']})
try {
 const page=await browser.newPage()
 await page.goto(origin+'/?python=1')
 await page.waitForFunction(()=>!!window.__webvspIsolated)
 const result=await page.evaluate(async code=>{
  const api=window.__webvspIsolated
  const blank=await api.captureBlankDesignBase()
  const result=await api.runIsolatedPython({bytes:blank.bytes,name:'truth'},code,'m2-truth',{solver:true,timeoutMs:290000})
  api.disposeIsolatedEngines()
  return {stdout:result.stdout,solver_launches:result.solver_launches}
 },code)
 const line=result.stdout.split('\n').find(line=>line.startsWith('WEBVSP_TRUTH='))
 assert.ok(line,result.stdout)
 const previous=waveOnly?JSON.parse(await readFile('/tmp/webvsp-m2-truth-raw.json','utf8')):{}
 const data={...previous,...JSON.parse(line.slice('WEBVSP_TRUTH='.length)),solver_launches:waveOnly?previous.solver_launches:result.solver_launches}
 await writeFile(process.env.WEBVSP_EVIDENCE_PATH??'/tmp/webvsp-m2-truth-raw.json',JSON.stringify(data,null,2))
 console.log('Raw native truth receipts saved')
} finally {await browser.close()}
