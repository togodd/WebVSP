import assert from 'node:assert/strict'
import { writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'

const origin=process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5195'
assert.ok(['localhost','127.0.0.1'].includes(new URL(origin).hostname))
const browser=await chromium.launch({executablePath:process.env.WEBVSP_TEST_CHROMIUM,args:['--no-sandbox','--enable-unsafe-swiftshader']})
try {
 const page=await browser.newPage()
 await page.route('**/__comp_mass__',r=>r.fulfill({body:'<!doctype html>',contentType:'text/html',headers:{'Cross-Origin-Opener-Policy':'same-origin','Cross-Origin-Embedder-Policy':'require-corp'}}))
 await page.goto(origin+'/__comp_mass__')
 const result=await page.evaluate(async()=>{
  const {captureBlankDesignBase,buildIsolatedDesign,inspectIsolatedDesign,inspectCompMass}=await import('/src/agent/isolatedSweep.ts')
  const base=await captureBlankDesignBase(), ref={ref:'sphere'}
  const candidate=await buildIsolatedDesign({bytes:base.bytes,name:'blank'},[
    {kind:'add_geometry',ref:'sphere',type:'ELLIPSOID',name:'Sphere'},
    {kind:'set_parameter',target:ref,parameter:{name:'Tess_U',group:'Shape'},value:65},
    {kind:'set_parameter',target:ref,parameter:{name:'Tess_W',group:'Shape'},value:65},
  ])
  const snapshot={bytes:candidate.bytes,name:'sphere'}, tree=await inspectIsolatedDesign(snapshot)
  const geometry=await inspectCompMass(snapshot,{length_unit:'m',reference_area:Math.PI})
  const mass=await inspectCompMass(snapshot,{length_unit:'m',densities_kg_m3:{[tree.geometries[0].id]:2},slices:100})
  const feet=await inspectCompMass(snapshot,{length_unit:'ft',densities_kg_m3:{[tree.geometries[0].id]:2},slices:100})
  let invalid=false
  try{await inspectCompMass(snapshot,{length_unit:'native',densities_kg_m3:{[tree.geometries[0].id]:2}})}catch{invalid=true}
  const after=await inspectIsolatedDesign(snapshot)
  return {geometry,mass,feet,invalid,hash:candidate.snapshotSha256,afterCount:after.geometries.length}
 })
 assert.equal(result.geometry.snapshot_sha256,result.hash)
 assert.equal(result.geometry.mass_properties,null)
 assert.ok(Math.abs(result.geometry.totals.wet_area/(4*Math.PI)-1)<.03,JSON.stringify(result.geometry))
 assert.ok(Math.abs(result.geometry.totals.wet_volume/(4*Math.PI/3)-1)<.03)
 assert.ok(Math.abs(result.mass.mass_properties.mass_kg/(8*Math.PI/3)-1)<.03,JSON.stringify(result.mass))
 assert.ok(Math.abs(result.mass.mass_properties.cg[0]-1)<.03)
 assert.ok(Math.abs(result.feet.mass_properties.mass_kg/result.mass.mass_properties.mass_kg-.3048**3)<1e-6)
 if(process.env.WEBVSP_TEST_RECEIPTS) await writeFile(process.env.WEBVSP_TEST_RECEIPTS,JSON.stringify(result,null,2))
 assert.equal(result.invalid,true);assert.equal(result.afterCount,1)
 console.log('PASS native sphere CSG area/volume and mass/CG within 3% of analytical oracle; exact snapshot, density guard and isolated source preserved')
}finally{await browser.close()}
