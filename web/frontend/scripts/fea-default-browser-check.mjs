// FEStruct and CFD meshes default to one thread in the browser, and a model that
// saved the flag on keeps it. A mesh still runs and writes its file either way.
// WEBVSP_TEST_PAGE=http://127.0.0.1:5191/?dualWasmProbe=1 WEBVSP_TEST_CHROMIUM=... node scripts/fea-default-browser-check.mjs
import assert from 'node:assert/strict'
import { chromium } from 'playwright-core'

const url = new URL(process.env.WEBVSP_TEST_PAGE ?? 'http://127.0.0.1:5191/?dualWasmProbe=1')
if (!['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname)) throw Error('Use a local development server')

const defaults = `import openvsp as vsp
wing = vsp.AddGeom('WING')
index = vsp.AddFeaStruct(wing)
assert vsp.GetFeaMeshVal(wing, index, vsp.CFD_PARALLEL_MESH_FLAG) == 0, 'a new structure should mesh on one thread'
assert vsp.GetCFDMeshVal(vsp.CFD_PARALLEL_MESH_FLAG) == 0, 'CFD settings should mesh on one thread'
vsp.SetFeaMeshVal(wing, index, vsp.CFD_PARALLEL_MESH_FLAG, 1)
assert vsp.GetFeaMeshVal(wing, index, vsp.CFD_PARALLEL_MESH_FLAG) == 1, 'the flag must still be settable'
True`

const mesh = `import openvsp as vsp
from pathlib import Path
Path('/work/fea').mkdir(exist_ok=True)
wing = vsp.AddGeom('WING')
index = vsp.AddFeaStruct(wing)
vsp.SetFeaMeshVal(wing, index, vsp.CFD_MAX_EDGE_LEN, 3.0)
vsp.SetFeaMeshVal(wing, index, vsp.CFD_MIN_EDGE_LEN, 0.5)
vsp.SetFeaMeshFileName(wing, index, vsp.FEA_NASTRAN_FILE_NAME, 'fea/default.nas')
vsp.ComputeFeaMesh(wing, index, vsp.FEA_NASTRAN_FILE_NAME)
out = Path('/work/fea/default.nas')
assert out.exists() and out.stat().st_size > 0, 'the mesh file was not written'
True`

const saved = `import openvsp as vsp
from pathlib import Path
Path('/work/fea').mkdir(exist_ok=True)
wing = vsp.AddGeom('WING')
index = vsp.AddFeaStruct(wing)
vsp.SetFeaMeshVal(wing, index, vsp.CFD_PARALLEL_MESH_FLAG, 1)
vsp.WriteVSPFile('/work/fea/parallel-on.vsp3')
vsp.ClearVSPModel()
vsp.ReadVSPFile('/work/fea/parallel-on.vsp3')
restored = vsp.FindGeoms()[0]
assert vsp.GetFeaMeshVal(restored, 0, vsp.CFD_PARALLEL_MESH_FLAG) == 1, 'a saved choice must be restored'
added = vsp.AddGeom('FUSELAGE')
assert vsp.GetFeaMeshVal(added, vsp.AddFeaStruct(added), vsp.CFD_PARALLEL_MESH_FLAG) == 0, 'a new structure after a load should still default to one thread'
True`

const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox', '--enable-unsafe-swiftshader'] })
try {
  const page = await browser.newPage({ locale: 'en-US', viewport: { width: 1440, height: 900 } })
  page.setDefaultTimeout(240000)
  const errors = []
  page.on('pageerror', e => errors.push(e.message))
  await page.goto(url.href)
  await page.waitForFunction(() => !!window.__runPython && !!document.querySelector('[data-ready="1"]'))
  const run = code => page.evaluate(c => window.__runPython(c), code)

  assert.equal(await run(defaults), true)
  console.log('PASS structures and CFD settings start single-threaded, and the flag is still settable')

  assert.equal(await run(mesh), true)
  console.log('PASS a default structure meshes and writes its file under /work')

  assert.equal(await run(saved), true)
  console.log('PASS a saved parallel flag is restored, new structures stay single-threaded')
  assert.deepEqual(errors, [])
} finally {
  await browser.close()
}
