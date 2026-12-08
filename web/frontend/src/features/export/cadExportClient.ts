/**
 * CAD Export client — routes STEP / STEP Stitch / IGES / STL / DegenGeom exports
 * to the default Native OpenVSP Sidecar (/api/native/export), with automatic
 * non-mutating fallback to the isolated browser WASM worker for non-STEP formats.
 */
import { agentBase } from '../../agent/httpClient'
import { runIsolatedNativeAnalysis } from '../../agent/isolatedSweep'
import { engineWriteFile, snapshotModel } from '../../api/wasmEngine'

export type CadExportFormat =
  | 'step'
  | 'step_stitch'
  | 'iges'
  | 'iges_stitch'
  | 'stl'
  | 'degen_geom'

export type CadLengthUnit = 'mm' | 'cm' | 'm' | 'in' | 'ft' | 'yd'
export type CadLabelDelim = 'comma' | 'underscore' | 'space' | 'none'
export type StepRepresentation = 'shell' | 'brep'

export interface CadExportOptions {
  len_unit: CadLengthUnit
  tolerance: number
  split_surfs: boolean
  split_subsurfs: boolean
  merge_points: boolean
  to_cubic: boolean
  to_cubic_tol: number
  trim_te: boolean
  merge_le_te: boolean
  label_id: boolean
  label_name: boolean
  label_surf_no: boolean
  label_split_no: boolean
  label_airfoil_part: boolean
  label_delim: CadLabelDelim
  step_representation: StepRepresentation
  multi_solid: boolean
  write_csv: boolean
  write_m: boolean
}

export const DEFAULT_CAD_EXPORT_OPTIONS: CadExportOptions = {
  len_unit: 'm',
  tolerance: 1e-6,
  split_surfs: true,
  split_subsurfs: false,
  merge_points: false,
  to_cubic: false,
  to_cubic_tol: 1e-6,
  trim_te: false,
  merge_le_te: false,
  label_id: true,
  label_name: true,
  label_surf_no: true,
  label_split_no: true,
  label_airfoil_part: true,
  label_delim: 'comma',
  step_representation: 'brep',
  multi_solid: false,
  write_csv: true,
  write_m: false,
}

export interface CadExportRequest {
  source: { kind: 'live' } | { kind: 'offline_file'; file: File }
  format: CadExportFormat
  set: number
  fileStem: string
  options: CadExportOptions
  saveToWorkspace?: boolean
  zh: boolean
  signal?: AbortSignal
}

export interface CadExportResult {
  filename: string
  sizeBytes: number
  engine: 'native_worker' | 'browser_wasm_fallback'
  fallbackReason?: string
  sha256?: string
  summary?: Record<string, unknown>
  workspacePath?: string
}

const WASM_MAX_OFFLINE_BYTES = 128 * 1024 * 1024

function triggerDownload(bytes: Uint8Array<ArrayBuffer>, filename: string, mime = 'application/octet-stream') {
  const blob = new Blob([bytes], { type: mime })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 4000)
}

function cleanStem(raw: string): string {
  const stripped = raw.replace(/\.vsp3$/i, '').replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^[._-]+|[._-]+$/g, '')
  return stripped || 'model'
}

function buildOptionsPayload(format: CadExportFormat, opts: CadExportOptions): Record<string, unknown> {
  if (format === 'step') {
    return {
      len_unit: opts.len_unit,
      tolerance: opts.tolerance,
      split_surfs: opts.split_surfs,
      split_subsurfs: opts.split_subsurfs,
      merge_points: opts.merge_points,
      to_cubic: opts.to_cubic,
      to_cubic_tol: opts.to_cubic_tol,
      trim_te: opts.trim_te,
      merge_le_te: opts.merge_le_te,
      label_id: opts.label_id,
      label_name: opts.label_name,
      label_surf_no: opts.label_surf_no,
      label_split_no: opts.label_split_no,
      label_airfoil_part: opts.label_airfoil_part,
      label_delim: opts.label_delim,
    }
  }
  if (format === 'step_stitch') {
    return {
      len_unit: opts.len_unit,
      tolerance: opts.tolerance,
      step_representation: opts.step_representation,
      to_cubic: opts.to_cubic,
      to_cubic_tol: opts.to_cubic_tol,
      label_id: opts.label_id,
      label_name: opts.label_name,
      label_surf_no: opts.label_surf_no,
      label_split_no: opts.label_split_no,
      label_delim: opts.label_delim,
    }
  }
  if (format === 'iges') {
    return {
      len_unit: opts.len_unit,
      split_surfs: opts.split_surfs,
      split_subsurfs: opts.split_subsurfs,
      to_cubic: opts.to_cubic,
      to_cubic_tol: opts.to_cubic_tol,
      trim_te: opts.trim_te,
      merge_le_te: opts.merge_le_te,
      label_id: opts.label_id,
      label_name: opts.label_name,
      label_surf_no: opts.label_surf_no,
      label_split_no: opts.label_split_no,
      label_airfoil_part: opts.label_airfoil_part,
      label_delim: opts.label_delim,
    }
  }
  if (format === 'iges_stitch') {
    return {
      len_unit: opts.len_unit,
      to_cubic: opts.to_cubic,
      to_cubic_tol: opts.to_cubic_tol,
      label_id: opts.label_id,
      label_name: opts.label_name,
      label_surf_no: opts.label_surf_no,
      label_split_no: opts.label_split_no,
      label_delim: opts.label_delim,
    }
  }
  if (format === 'stl') {
    return { multi_solid: opts.multi_solid }
  }
  return { write_csv: opts.write_csv, write_m: opts.write_m }
}

export async function runCadExport(req: CadExportRequest): Promise<CadExportResult> {
  const stem = cleanStem(req.fileStem)
  const optsPayload = buildOptionsPayload(req.format, req.options)

  let vsp3Bytes: Uint8Array<ArrayBuffer>
  let modelName: string
  if (req.source.kind === 'live') {
    const snap = await snapshotModel()
    vsp3Bytes = snap.bytes
    modelName = snap.name || `${stem}.vsp3`
  } else {
    const buf = await req.source.file.arrayBuffer()
    vsp3Bytes = new Uint8Array(buf)
    modelName = req.source.file.name || `${stem}.vsp3`
  }

  let fallbackReason: string | undefined
  try {
    const form = new FormData()
    form.append('file', new Blob([vsp3Bytes], { type: 'application/octet-stream' }), modelName)
    form.append('format', req.format)
    form.append('set', String(req.set))
    form.append('file_stem', stem)
    form.append('options', JSON.stringify(optsPayload))

    const res = await fetch(`${agentBase()}/api/native/export`, {
      method: 'POST',
      body: form,
      signal: req.signal,
    })

    if (res.ok) {
      const ab = await res.arrayBuffer()
      const outBytes = new Uint8Array(ab)
      const filename =
        res.headers.get('X-WebVSP-Export-Filename') ||
        `${stem}.${req.format === 'step' || req.format === 'step_stitch' ? 'stp' : req.format}`
      const sha256 = res.headers.get('X-WebVSP-Export-SHA256') || undefined
      const rawSummary = res.headers.get('X-WebVSP-Export-Summary')
      let summary: Record<string, unknown> | undefined
      if (rawSummary) {
        try {
          summary = JSON.parse(rawSummary) as Record<string, unknown>
        } catch {
          summary = undefined
        }
      }
      let workspacePath: string | undefined
      if (req.saveToWorkspace) {
        workspacePath = `/work/${filename}`
        await engineWriteFile(workspacePath, outBytes)
      }
      triggerDownload(outBytes, filename, res.headers.get('Content-Type') || 'application/octet-stream')
      return {
        filename,
        sizeBytes: outBytes.byteLength,
        engine: 'native_worker',
        sha256,
        summary,
        workspacePath,
      }
    }

    let detailCode = ''
    let detailMsg = `HTTP ${res.status}`
    try {
      const errJson = (await res.json()) as { detail?: string | { code?: string; message?: string } }
      if (typeof errJson.detail === 'string') detailMsg = errJson.detail
      else if (errJson.detail) {
        detailCode = errJson.detail.code || ''
        detailMsg = errJson.detail.message || detailMsg
      }
    } catch {
      /* ignore */
    }
    if (res.status === 503 || detailCode === 'NATIVE_WORKER_UNAVAILABLE') {
      fallbackReason = detailMsg
    } else {
      throw new Error(detailMsg)
    }
  } catch (err) {
    if (fallbackReason === undefined) {
      if (err instanceof TypeError || (err instanceof Error && /Failed to fetch|NetworkError/i.test(err.message))) {
        fallbackReason = err.message
      } else {
        throw err
      }
    }
  }

  // Fallback path when vsp-worker or agent backend is unreachable
  if (req.format === 'step' || req.format === 'step_stitch') {
    throw new Error(
      req.zh
        ? `STEP 导出需要 Native OpenVSP Sidecar (vsp-worker) 支持（当前不可达：${fallbackReason}）。请启动默认 Docker Compose 栈，或改选 IGES / STL / DegenGeom 浏览器离线导出。`
        : `STEP export requires the native vsp-worker sidecar (currently unreachable: ${fallbackReason}). Start the default Docker Compose stack or choose IGES / STL / DegenGeom for browser WASM export.`,
    )
  }
  if (req.source.kind === 'offline_file' && vsp3Bytes.byteLength > WASM_MAX_OFFLINE_BYTES) {
    throw new Error(
      req.zh
        ? '大型离线模型导出需要 Native Sidecar (vsp-worker)，当前无法在浏览器 WASM 内存上限内完成。'
        : 'Large offline model export requires the native vsp-worker sidecar and exceeds browser WASM memory limits.',
    )
  }

  if (req.signal?.aborted) {
    throw new DOMException('Export cancelled', 'AbortError')
  }
  const res = await runIsolatedNativeAnalysis(
    { bytes: vsp3Bytes, name: modelName },
    {
      analysis: 'export_cad',
      export_format: req.format,
      set: req.set,
      file_stem: stem,
      export_options: optsPayload,
    },
  )
  if (req.signal?.aborted) {
    throw new DOMException('Export cancelled', 'AbortError')
  }
  const products = res.products ?? []
  const primary = products[0]
  if (!primary) {
    throw new Error(req.zh ? '浏览器 WASM 导出未生成文件。' : 'Browser WASM export produced no file.')
  }
  let workspacePath: string | undefined
  for (const prod of products) {
    if (req.saveToWorkspace) {
      const path = `/work/${prod.name}`
      await engineWriteFile(path, prod.bytes)
      if (!workspacePath) workspacePath = path
    }
    triggerDownload(prod.bytes, prod.name)
  }
  return {
    filename: products.length > 1 ? products.map((p) => p.name).join(', ') : primary.name,
    sizeBytes: products.reduce((acc, p) => acc + p.bytes.byteLength, 0),
    engine: 'browser_wasm_fallback',
    fallbackReason,
    sha256: primary.sha256,
    workspacePath,
  }
}
