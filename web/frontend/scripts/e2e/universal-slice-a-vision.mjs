// Provider-free native oracle. Starts a disposable local Vite server, with no app/Agent data.
import assert from 'node:assert/strict'
import { readFile, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { createServer } from 'vite'
import { chromium } from 'playwright-core'

const [inputPath, outputPath] = process.argv.slice(2)
const input = JSON.parse(await readFile(inputPath, 'utf8'))
const root = fileURLToPath(new URL('../..', import.meta.url))
const server = await createServer({ root, configFile: false, logLevel: 'error', server: {
  host: '127.0.0.1', port: 0, headers: {
    'Cross-Origin-Opener-Policy': 'same-origin', 'Cross-Origin-Embedder-Policy': 'require-corp',
  },
}})
server.middlewares.use('/__vision__', (_req,res) => { res.setHeader('Content-Type','text/html'); res.end('<!doctype html><title>Disposable native vision oracle</title>') })
await server.listen()
const origin = server.resolvedUrls.local[0].replace(/\/$/, '')
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox', '--disable-dev-shm-usage'] })
const context = await browser.newContext()
const externalRequests = []
await context.route('**/*', route => {
  if (new URL(route.request().url()).origin === origin) return route.continue()
  externalRequests.push(route.request().url()); return route.abort()
})

// Every invocation creates a separate engine lifetime. All native calls are queued.
async function native(input) {
  const { default: load } = await import('/wasm/vsp_worker.js')
  const vsp = await load({ print:()=>{}, printErr:()=>{} })
  let id=0, ready=false
  const pending=new Map()
  const poll=setInterval(()=>{
    for(const m of JSON.parse(vsp.take()).out??[]) {
      if(m.type==='engine_ready')ready=true
      if(m.t==='result'&&pending.has(m.id)) {
        const p=pending.get(m.id); pending.delete(m.id);clearTimeout(p.timeout)
        if(m.ok)p.resolve(m.bin?vsp.takeBinary(m.id):m.value)
        else p.reject(Error(m.error))
      }
    }
  },8)
  const call=(op,a='',b='',n=0)=>new Promise((resolve,reject)=>{
    const i=++id,timeout=setTimeout(()=>{pending.delete(i);reject(Error(op+' timeout'))},30000)
    pending.set(i,{resolve,reject,timeout});vsp.call(i,op,a,b,n)
  })
  const api=(name,shape,...args)=>call('liveApi',name,`${shape}\x1f${args.length};${args.map(v=>`${new TextEncoder().encode(String(v)).length}:${v}`).join('')}`)
  const toBase64=bytes=>{let text='';for(let start=0;start<bytes.length;start+=8192)text+=String.fromCharCode(...bytes.subarray(start,start+8192));return btoa(text)}
  const deadline=Date.now()+30000
  try {
    while(!ready&&Date.now()<deadline)await new Promise(r=>setTimeout(r,10))
    if(!ready)throw Error('Native ready timeout')
    vsp.FS.mkdirTree('/work')
    let geom
    if(input.snapshot) {
      const data=Uint8Array.from(atob(input.snapshot),c=>c.charCodeAt(0))
      const sha=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',data))).map(v=>v.toString(16).padStart(2,'0')).join('')
      if(sha!==input.sha256)throw Error('Independent frozen SHA differs')
      vsp.FS.writeFile('/work/input.vsp3',data)
      const opened=await call('readFile','/work/input.vsp3')
      if(!opened.ok)throw Error('Native reopen failed')
      geom=(await call('model')).geoms.find(g=>g.type.toUpperCase()==='WING').id
    } else {
      await call('newModel')
      geom=(await call('addGeom','WING')).id
      await api('SetDriverGroup','siiii',geom,1,1,5,6)
      const parms=[]
      for(const parm of await call('geomParmIDs',geom))parms.push(await call('liveParmInfo',parm))
      for(const [name,group,value] of [['Span','XSec_1',input.span/2],['Root_Chord','XSec_1',input.chord],
          ['Tip_Chord','XSec_1',input.chord],['Sweep','XSec_1',0],['Dihedral','XSec_1',0]]) {
        const parm=parms.find(p=>p.name===name&&p.group===group)
        if(!parm)throw Error('Missing native parameter '+name+' '+group)
        await call('setParm',parm.id,'',value)
      }
      if(input.body_length) {
        const body=(await call('addGeom','FUSELAGE')).id
        for(const parm of await call('geomParmIDs',body)) {
          const info=await call('liveParmInfo',parm)
          if(info.name==='Length'&&info.group==='Design')await call('setParm',info.id,'',input.body_length)
        }
      }
    }
    const geometry=(await call('model')).geoms
    const parameterIds=(await Promise.all(geometry.map(g=>call('geomParmIDs',g.id)))).flat()
    const parameters=[]
    for(const parm of parameterIds) {
      const info=await call('liveParmInfo',parm)
      if(['TotalSpan','TotalArea','Taper','Sweep','TotalChord','Length'].includes(info.name))parameters.push(info)
    }
    parameters.sort((a,b)=>a.id.localeCompare(b.id))
    const bytes=await call('mesh',geom)
    const { renderEngineeringViews }=await import('/src/viewport/renderEngineeringViews.ts')
    const renders={}
    for(const view of ['top_ortho','side_ortho','front_ortho']) {
      const r=await renderEngineeringViews([bytes.buffer.slice(bytes.byteOffset,bytes.byteOffset+bytes.byteLength)],{length_unit:'m',silhouette_view:view})
      renders[view]={...r,bytes:undefined,png:toBase64(r.bytes)}
    }
    await call('writeFile','/work/frozen.vsp3')
    const saved=vsp.FS.readFile('/work/frozen.vsp3')
    const sha256=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',saved))).map(v=>v.toString(16).padStart(2,'0')).join('')
    return {geometry,snapshot:toBase64(saved),sha256,geom,parameters,renders}
  } finally {clearInterval(poll);for(const p of pending.values())clearTimeout(p.timeout)}
}

try {
  const page=await context.newPage();await page.goto(origin+'/__vision__')
  const built=await page.evaluate(native,input)
  await page.close()
  const tab=await context.newPage();await tab.goto(origin+'/__vision__')
  const reopened=await tab.evaluate(native,{snapshot:built.snapshot,sha256:built.sha256})
  await tab.close()
  assert.deepEqual(reopened.parameters,built.parameters)
  assert.equal(reopened.geom,built.geom)
  assert.deepEqual(reopened.renders.top_ortho.bounds,built.renders.top_ortho.bounds)
  assert.equal(externalRequests.length,0)
  await writeFile(outputPath,JSON.stringify({built,reopened,external_requests:externalRequests}))
} finally {await context.close();await browser.close();await server.close()}
