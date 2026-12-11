/**
 * Compact Deliverable Strip:
 * Surfaces downloadable artifacts (.stl / .csv / .md / .vsp3 / .pdf / .html),
 * 1-click 3D preview for candidate artifacts, 1-click .adb Cp field loading,
 * and 1-click send-to-Python-console for vsp_python tool scripts.
 */
import { useMemo, useState } from 'react'
import { agentFetch } from '../../agent/httpClient'
import { useAgent } from '../../agent/store'
import type { A3Event } from '../../agent/workbench/api3'
import { readEngineFile } from '../../api/wasmEngine'
import { WORKSPACE_ROOT } from '../../api/workspacePath'
import { useConsole } from '../../domain/console/consoleStore'
import { useT } from '../../i18n'
import {
  artifactRawPath,
  openProjectAdbArtifact,
  previewProjectCandidate,
} from '../../kernel/transport/candidateArtifacts'
import { triggerBlobDownload } from '../../lib/download'
import { asRecord } from '../../lib/records'
import { useLayoutStore } from '../../shell/layoutStore'
import { RenderImageLightbox } from './RenderImageLightbox'

const DOWNLOADABLE_PRODUCT_RE = /\.(?:stp|step|igs|iges|stl|obj|svg|dxf|bem|tri|msh|p3d|csv|dat|inp|bdf|nas)$/i
const ENGINEERING_CODE_RE = /(?:^|\n)\s*(?:import|from)\s+(?:aerolib|aerosandbox|neuralfoil|casadi)\b/

interface DeliverableItem {
  key: string
  kind: 'candidate' | 'adb' | 'file' | 'script' | 'image'
  label: string
  ref?: string
  casesRef?: string
  polarRef?: string
  ownPolar?: boolean
  code?: string
  scriptPath?: string
}

function canonicalWorkScriptPath(raw: string): string | null {
  let clean = raw.trim().replace(/\\/g, '/')
  while (clean.startsWith('./')) clean = clean.slice(2)
  if (clean.startsWith(`${WORKSPACE_ROOT}/`)) clean = clean.slice(WORKSPACE_ROOT.length + 1)
  else if (clean.startsWith('work/')) clean = clean.slice('work/'.length)
  else if (clean.startsWith('/')) return null
  const parts = clean.split('/').filter(Boolean)
  if (!parts.length || parts.some((seg) => seg === '.' || seg === '..')) return null
  return `${WORKSPACE_ROOT}/${parts.join('/')}`
}

export function DeliverableStrip({ events }: { events: A3Event[] }) {
  const t = useT()
  const projectId = useAgent((s) => s.projectId)
  const [busyKey, setBusyKey] = useState<string | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)
  const [previewImg, setPreviewImg] = useState<{ ref: string; label: string } | null>(null)

  const items = useMemo(() => {
    const out: DeliverableItem[] = []
    const seen = new Set<string>()
    const push = (item: DeliverableItem) => {
      if (seen.has(item.key)) return
      seen.add(item.key)
      out.push(item)
    }

    const failedCallIds = new Set<string>()
    const completedCallIds = new Set<string>()
    const engineeringCallIds = new Set<string>()
    const polarBySnapshot = new Map<string, string>()
    const recordPolar = (container: Record<string, unknown>, fallbackSnap: string) => {
      const snap = typeof container.snapshot_sha256 === 'string' && container.snapshot_sha256 ? container.snapshot_sha256 : fallbackSnap
      if (!snap) return
      const products = Array.isArray(container.products) ? container.products : []
      for (const rawProd of products) {
        const prod = asRecord(rawProd)
        const ref = typeof prod.artifact_ref === 'string' ? prod.artifact_ref : ''
        const name = typeof prod.name === 'string' ? prod.name : ''
        if (ref && /\.polar$/i.test(name)) {
          polarBySnapshot.set(snap, ref)
        }
      }
    }
    for (const ev of events) {
      if (ev.type === 'tool_result') {
        const p = asRecord(ev.payload)
        const cid = typeof p.call_id === 'string' ? p.call_id : ''
        if (cid) completedCallIds.add(cid)
        if (p.ok === false && cid) {
          failedCallIds.add(cid)
        } else if (p.ok !== false) {
          const d = asRecord(p.data)
          if (cid && d.runtime === 'engineering') {
            engineeringCallIds.add(cid)
          }
          const topSnap = typeof d.snapshot_sha256 === 'string' ? d.snapshot_sha256 : ''
          recordPolar(d, topSnap)
          if (Array.isArray(d.batch)) {
            for (const rawItem of d.batch) recordPolar(asRecord(rawItem), topSnap)
          }
        }
      }
    }

    let scriptCount = 0
    for (let i = events.length - 1; i >= 0 && out.length < 8; i--) {
      const ev = events[i]
      const p = asRecord(ev.payload)
      if (ev.type === 'artifact') {
        const ref = String(p.artifact_id ?? p.id ?? p.ref ?? '')
        const name = String(p.name ?? p.label ?? p.type ?? t('copilot.deliverable.fallbackArtifact'))
        const kindStr = String(p.type ?? p.kind ?? '')
        if (!ref) continue
        if (kindStr === 'design_candidate_vsp3') {
          push({ key: `cand:${ref}`, kind: 'candidate', label: name, ref })
        } else if (
          kindStr === 'engineering_views_png' ||
          kindStr === 'visual_diff_overlay_png' ||
          /\.png$/i.test(name)
        ) {
          push({ key: `img:${ref}`, kind: 'image', label: name, ref })
        } else if (/\.adb$/i.test(name) || kindStr.includes('adb')) {
          push({ key: `adb:${ref}`, kind: 'adb', label: name, ref })
        } else {
          push({ key: `file:${ref}`, kind: 'file', label: name, ref })
        }
      } else if (ev.type === 'tool_result' && p.ok !== false) {
        const tool = String(p.tool ?? p.name ?? '')
        const data = asRecord(p.data)
        const candRef = typeof data.candidate_ref === 'string' ? data.candidate_ref : ''
        if (candRef) {
          const label =
            typeof data.label === 'string' && data.label
              ? data.label
              : t('copilot.deliverable.candidateFallback', { ref: candRef.slice(0, 8) })
          push({ key: `cand:${candRef}`, kind: 'candidate', label, ref: candRef })
        }
        const adbRef = typeof data.adb_artifact_ref === 'string' ? data.adb_artifact_ref : ''
        if (adbRef) {
          push({
            key: `adb:${adbRef}`,
            kind: 'adb',
            label: typeof data.label === 'string' ? `${data.label}.adb` : 'VSPAERO.adb',
            ref: adbRef,
            casesRef: typeof data.cases_artifact_ref === 'string' ? data.cases_artifact_ref : undefined,
            polarRef: typeof data.polar_artifact_ref === 'string' ? data.polar_artifact_ref : undefined,
          })
        }
        const pushProductsAdb = (container: Record<string, unknown>) => {
          const products = Array.isArray(container.products) ? container.products : []
          if (!products.length) return
          let foundAdb: { ref: string; name: string } | null = null
          let casesRef: string | undefined
          let polarRef: string | undefined
          for (const rawProd of products) {
            const prod = asRecord(rawProd)
            const ref = typeof prod.artifact_ref === 'string' ? prod.artifact_ref : ''
            const name = typeof prod.name === 'string' ? prod.name : ''
            if (!ref || !name) continue
            if (/\.adb\.cases$/i.test(name)) casesRef = ref
            else if (/\.adb$/i.test(name)) foundAdb = { ref, name }
            else if (/\.polar$/i.test(name)) polarRef = ref
            else if (DOWNLOADABLE_PRODUCT_RE.test(name)) {
              push({ key: `file:${ref}`, kind: 'file', label: name.split('/').pop() || name, ref })
            }
          }
          if (foundAdb) {
            const snapSha =
              typeof container.snapshot_sha256 === 'string' && container.snapshot_sha256
                ? container.snapshot_sha256
                : typeof data.snapshot_sha256 === 'string'
                  ? data.snapshot_sha256
                  : ''
            const matchedPolar = polarRef ?? (snapSha ? polarBySnapshot.get(snapSha) : undefined)
            const snapLabel =
              typeof container.snapshot_label === 'string' && container.snapshot_label
                ? `${container.snapshot_label}.adb`
                : typeof data.snapshot_label === 'string' && data.snapshot_label
                  ? `${data.snapshot_label}.adb`
                  : foundAdb.name
            push({
              key: `adb:${foundAdb.ref}`,
              kind: 'adb',
              label: snapLabel,
              ref: foundAdb.ref,
              casesRef,
              polarRef: matchedPolar,
              ownPolar: Boolean(polarRef),
            })
          }
        }
        pushProductsAdb(data)
        if (Array.isArray(data.batch)) {
          // Prefer sweep .adb items (carrying their own .polar) before polar-less stability .adb items.
          const batchItems = data.batch.map(asRecord)
          const hasOwnPolar = (c: Record<string, unknown>) =>
            Array.isArray(c.products) && c.products.some(rp => /\.polar$/i.test(String(asRecord(rp).name ?? '')))
          for (const item of batchItems) if (hasOwnPolar(item)) pushProductsAdb(item)
          for (const item of batchItems) if (!hasOwnPolar(item)) pushProductsAdb(item)
        }
        const viewImg = asRecord(data.view_image)
        const viewImgRef = typeof viewImg.artifact_ref === 'string' ? viewImg.artifact_ref : ''
        if (viewImgRef) {
          const ident = asRecord(data.model_identity)
          const imgLabel =
            typeof ident.label === 'string' && ident.label
              ? `${ident.label} (4-view)`
              : typeof viewImg.name === 'string' && viewImg.name
                ? viewImg.name
                : '4-view.png'
          push({ key: `img:${viewImgRef}`, kind: 'image', label: imgLabel, ref: viewImgRef })
        }
        const overlayRef = typeof data.overlay_artifact_ref === 'string' ? data.overlay_artifact_ref : ''
        if (overlayRef) {
          push({ key: `img:${overlayRef}`, kind: 'image', label: 'visual_diff.png', ref: overlayRef })
        }
        const reportObj = asRecord(data.report)
        const reportViews = Array.isArray(reportObj.views) ? reportObj.views : []
        for (const rawView of reportViews) {
          const vw = asRecord(rawView)
          const vwOverlay = typeof vw.overlay_artifact_ref === 'string' ? vw.overlay_artifact_ref : ''
          if (vwOverlay) {
            const vtype = typeof vw.view_type === 'string' && vw.view_type ? `visual_diff_${vw.view_type}.png` : 'visual_diff.png'
            push({ key: `img:${vwOverlay}`, kind: 'image', label: vtype, ref: vwOverlay })
          }
        }
        const artRef = typeof data.artifact_ref === 'string' ? data.artifact_ref : ''
        if (artRef && !candRef && !adbRef && !viewImgRef) {
          const name = String(data.name ?? data.path ?? tool)
          push({ key: `file:${artRef}`, kind: 'file', label: name.split('/').pop() || name, ref: artRef })
        }
      } else if (ev.type === 'tool_call') {
        const tool = String(p.tool ?? p.name ?? '')
        const callId = typeof p.call_id === 'string' ? p.call_id : ''
        if (callId && (failedCallIds.has(callId) || engineeringCallIds.has(callId))) continue
        const args = asRecord(p.args ?? p.input)
        if (args.runtime === 'engineering') continue
        if ((tool === 'run_python' || tool === 'vsp_python' || tool === 'vsp_study') && scriptCount < 1) {
          const scriptPath = typeof args.script_path === 'string' && args.script_path.trim() ? args.script_path.trim() : ''
          const inlineCode = typeof args.code === 'string' && args.code.trim() ? args.code : ''
          if (inlineCode && ENGINEERING_CODE_RE.test(inlineCode)) continue
          if (scriptPath && tool === 'run_python' && args.runtime !== 'vsp' && callId && !completedCallIds.has(callId)) {
            continue
          }
          if (scriptPath) {
            scriptCount++
            const baseName = scriptPath.split('/').pop() || scriptPath
            push({
              key: `script:${scriptPath}`,
              kind: 'script',
              label: baseName,
              scriptPath,
            })
          } else if (inlineCode) {
            scriptCount++
            push({
              key: `script:${ev.seq}`,
              kind: 'script',
              label: typeof args.label === 'string' && args.label ? `${args.label}.py` : `${tool}.py`,
              code: inlineCode,
            })
          }
        }
      }
    }
    // Ensure sweep .adb deliverables with their own .polar appear before polar-less stability .adb pills.
    const adbIndices: number[] = []
    const adbItems: DeliverableItem[] = []
    out.forEach((item, idx) => {
      if (item.kind === 'adb') {
        adbIndices.push(idx)
        adbItems.push(item)
      }
    })
    if (adbItems.length > 1) {
      adbItems.sort((a, b) => Number(Boolean(b.ownPolar)) - Number(Boolean(a.ownPolar)))
      adbIndices.forEach((idx, i) => { out[idx] = adbItems[i] })
    }
    return out
  }, [events, t])

  if (!items.length || !projectId) return null

  const runItem = async (item: DeliverableItem) => {
    if (busyKey) return
    setErrorMsg(null)
    if (item.kind === 'script') {
      if (item.scriptPath) {
        const canonical = canonicalWorkScriptPath(item.scriptPath)
        if (!canonical) {
          setErrorMsg(t('copilot.deliverable.invalidScriptPath', { path: item.scriptPath }))
          return
        }
        setBusyKey(item.key)
        try {
          let bytes: Uint8Array
          try {
            bytes = await readEngineFile(canonical)
          } catch {
            const rel = canonical.startsWith(`${WORKSPACE_ROOT}/`)
              ? canonical.slice(WORKSPACE_ROOT.length + 1)
              : canonical
            const resp = await agentFetch(
              `/api/projects/${encodeURIComponent(projectId)}/workspace/file?path=${encodeURIComponent(rel)}`,
            )
            if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
            bytes = new Uint8Array(await resp.arrayBuffer())
          }
          const text = new TextDecoder('utf-8', { fatal: false }).decode(bytes)
          useConsole.getState().setActiveScriptPath(canonical)
          useConsole.getState().requestScript(text)
          useLayoutStore.getState().setDeckOpen(true, 'python')
        } catch (err) {
          setErrorMsg(err instanceof Error ? err.message : String(err))
        } finally {
          setBusyKey(null)
        }
        return
      }
      if (item.code) {
        useConsole.getState().setActiveScriptPath(null)
        useConsole.getState().requestScript(item.code)
        useLayoutStore.getState().setDeckOpen(true, 'python')
        return
      }
    }
    if (item.kind === 'image' && item.ref) {
      setPreviewImg({ ref: item.ref, label: item.label })
      return
    }
    setBusyKey(item.key)
    try {
      if (item.kind === 'file' && item.ref) {
        const resp = await agentFetch(artifactRawPath(projectId, item.ref), { cache: 'no-store' })
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
        triggerBlobDownload(await resp.blob(), item.label || 'artifact', 10000)
      } else if (item.kind === 'candidate' && item.ref) {
        await previewProjectCandidate(projectId, item.ref)
      } else if (item.kind === 'adb' && item.ref) {
        await openProjectAdbArtifact({
          projectId,
          adbRef: item.ref,
          casesRef: item.casesRef,
          polarRef: item.polarRef,
          name: item.label,
        })
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : String(err))
    } finally {
      setBusyKey(null)
    }
  }

  return (
    <div className="deliverable-strip" data-testid="deliverable-strip">
      {items.map((item) => {
        const glyph =
          item.kind === 'candidate'
            ? '◇'
            : item.kind === 'adb'
              ? '◈'
              : item.kind === 'image'
                ? '▣'
                : item.kind === 'script'
                  ? '◧'
                  : '↓'
        const hint =
          item.kind === 'candidate'
            ? t('copilot.deliverable.hintCandidate')
            : item.kind === 'adb'
              ? t('copilot.deliverable.hintAdb')
              : item.kind === 'image'
                ? t('copilot.deliverable.hintImage')
                : item.kind === 'script'
                  ? t('copilot.deliverable.hintScript')
                  : t('copilot.deliverable.hintFile')
        return (
          <button
            key={item.key}
            type="button"
            className="deliverable-pill"
            disabled={busyKey === item.key}
            title={`${item.label} · ${hint}`}
            onClick={() => void runItem(item)}
          >
            <span aria-hidden="true">{glyph}</span>
            <span>{item.label}</span>
          </button>
        )
      })}
      {errorMsg && (
        <span className="deliverable-error" role="alert" style={{ fontSize: 11, color: 'var(--danger)' }}>
          {errorMsg}
        </span>
      )}
      {previewImg && (
        <RenderImageLightbox
          projectId={projectId}
          artifactRef={previewImg.ref}
          label={previewImg.label}
          onClose={() => setPreviewImg(null)}
        />
      )}
    </div>
  )
}
