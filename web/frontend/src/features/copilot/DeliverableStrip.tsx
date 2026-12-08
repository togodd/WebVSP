/**
 * Compact Deliverable Strip:
 * Surfaces downloadable artifacts (.stl / .csv / .md / .vsp3 / .pdf / .html),
 * 1-click 3D preview for candidate artifacts, 1-click .adb Cp field loading,
 * and 1-click send-to-Python-console for vsp_python tool scripts.
 */
import { useMemo, useState } from 'react'
import { useAgent } from '../../agent/store'
import type { A3Event } from '../../agent/workbench/api3'
import { useConsole } from '../../console/consoleStore'
import { useLocale } from '../../i18n'
import {
  artifactRawUrl,
  openProjectAdbArtifact,
  previewProjectCandidate,
} from '../../kernel/transport/candidateArtifacts'
import { useLayoutStore } from '../../shell/layoutStore'

interface DeliverableItem {
  key: string
  kind: 'candidate' | 'adb' | 'file' | 'script'
  label: string
  ref?: string
  casesRef?: string
  polarRef?: string
  ownPolar?: boolean
  code?: string
}

function asRecord(v: unknown): Record<string, unknown> {
  return v && typeof v === 'object' && !Array.isArray(v) ? (v as Record<string, unknown>) : {}
}

export function DeliverableStrip({ events }: { events: A3Event[] }) {
  const zh = useLocale((s) => s.locale === 'zh')
  const projectId = useAgent((s) => s.projectId)
  const [busyKey, setBusyKey] = useState<string | null>(null)
  const [errorMsg, setErrorMsg] = useState<string | null>(null)

  const items = useMemo(() => {
    const out: DeliverableItem[] = []
    const seen = new Set<string>()
    const push = (item: DeliverableItem) => {
      if (seen.has(item.key)) return
      seen.add(item.key)
      out.push(item)
    }

    const failedCallIds = new Set<string>()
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
        if (p.ok === false && typeof p.call_id === 'string' && p.call_id) {
          failedCallIds.add(p.call_id)
        } else if (p.ok !== false) {
          const d = asRecord(p.data)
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
        const name = String(p.name ?? p.label ?? p.type ?? (zh ? '产物' : 'artifact'))
        const kindStr = String(p.type ?? p.kind ?? '')
        if (!ref) continue
        if (kindStr === 'design_candidate_vsp3') {
          push({ key: `cand:${ref}`, kind: 'candidate', label: name, ref })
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
              : zh
                ? `候选 ${candRef.slice(0, 8)}`
                : `Candidate ${candRef.slice(0, 8)}`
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
        const artRef = typeof data.artifact_ref === 'string' ? data.artifact_ref : ''
        if (artRef && !candRef && !adbRef) {
          const name = String(data.name ?? data.path ?? tool)
          push({ key: `file:${artRef}`, kind: 'file', label: name.split('/').pop() || name, ref: artRef })
        }
      } else if (ev.type === 'tool_call') {
        const tool = String(p.tool ?? p.name ?? '')
        const callId = typeof p.call_id === 'string' ? p.call_id : ''
        if (callId && failedCallIds.has(callId)) continue
        const args = asRecord(p.args ?? p.input)
        if ((tool === 'vsp_python' || tool === 'vsp_study') && typeof args.code === 'string' && args.code.trim() && scriptCount < 1) {
          scriptCount++
          push({
            key: `script:${ev.seq}`,
            kind: 'script',
            label: typeof args.label === 'string' && args.label ? `${args.label}.py` : `${tool}.py`,
            code: args.code,
          })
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
  }, [events, zh])

  if (!items.length || !projectId) return null

  const runItem = async (item: DeliverableItem) => {
    if (busyKey) return
    setErrorMsg(null)
    if (item.kind === 'script' && item.code) {
      useConsole.getState().requestScript(item.code)
      useLayoutStore.getState().setDeckOpen(true, 'python')
      return
    }
    setBusyKey(item.key)
    try {
      if (item.kind === 'file' && item.ref) {
        const resp = await fetch(artifactRawUrl(projectId, item.ref), { cache: 'no-store' })
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
        const blob = await resp.blob()
        const url = URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url
        a.download = item.label || 'artifact'
        a.click()
        window.setTimeout(() => URL.revokeObjectURL(url), 10000)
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
          item.kind === 'candidate' ? '◇' : item.kind === 'adb' ? '◈' : item.kind === 'script' ? '◧' : '↓'
        const hint =
          item.kind === 'candidate'
            ? zh ? '在 3D 视口预览候选' : 'Preview candidate in 3D'
            : item.kind === 'adb'
              ? zh ? '叠加气动压力场 (ΔCp)' : 'Load ΔCp field overlay'
              : item.kind === 'script'
                ? zh ? '送入 Python 控制台' : 'Open in Python console'
                : zh ? '下载交付产物' : 'Download deliverable'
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
    </div>
  )
}
