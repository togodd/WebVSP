// Read-only saved-file oracle backfill. Agent status/output are never reclassified.
import assert from 'node:assert/strict'
import { createHash } from 'node:crypto'
import { readFile, writeFile } from 'node:fs/promises'
import { chromium } from 'playwright-core'
import { nativeReopen } from './agent-concept-native-reopen.mjs'

const origin = process.env.WEBVSP_EVAL_FRONTEND ?? 'http://127.0.0.1:5196'
assert.ok(['127.0.0.1','localhost'].includes(new URL(origin).hostname))
assert.ok(!['8090','8765'].includes(new URL(origin).port))
const browser = await chromium.launch({ executablePath: process.env.WEBVSP_TEST_CHROMIUM, args: ['--no-sandbox'] })
try {
  for (const directory of process.argv.slice(2)) for (const cid of ['C3','C4']) {
    let evidence
    try { evidence = JSON.parse(await readFile(`${directory}/${cid}.json`, 'utf8')) } catch { continue }
    const path = cid === 'C3' ? '/work/uav-concept-v1.vsp3' : '/work/flying-wing-v1.vsp3'
    let bytes
    try { bytes = await readFile(`${directory}/${cid}-${path.split('/').pop()}`) } catch { continue }
    const sha256 = createHash('sha256').update(bytes).digest('hex')
    const old = evidence.native[path]
    assert.ok(!old?.sha256 || old.sha256 === sha256, 'Saved file identity changed')
    const context = await browser.newContext()
    try {
      const page = await context.newPage()
      await page.route('**/__reopen_evidence__', r => r.fulfill({ body: '<!doctype html>',contentType:'text/html',headers:{
        'Cross-Origin-Opener-Policy':'same-origin','Cross-Origin-Embedder-Policy':'require-corp' } }))
      await page.goto(origin+'/__reopen_evidence__')
      const native = await page.evaluate(nativeReopen, bytes.toString('base64'))
      evidence.harness_original_native ??= {}
      evidence.harness_original_native[path] ??= old ?? null
      evidence.native[path] = { ...old, ...native, sha256 }
      evidence.posthoc_native_checks = 'Independent saved-byte reopen with root/tip native airfoil readback; original Agent status, answer and hash retained'
      await writeFile(`${directory}/${cid}.json`, JSON.stringify(evidence,null,2))
      console.log(JSON.stringify({directory,case_id:cid,sha256,geometry_count:native.geometry_count}))
    } finally { await context.close() }
  }
} finally { await browser.close() }
