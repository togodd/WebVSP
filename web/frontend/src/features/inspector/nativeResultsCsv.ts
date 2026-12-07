/**
 * Native OpenVSP `ResultsMgr` CSV export helper using the already-bound
 * `vsp::WriteResultsCSVFile(id, fileName)` bridge (`live_api_table.inc`).
 */
import { api } from '../../api/client'
import { persistWorkspaceNow, readEngineFile, workspaceEngineFs } from '../../api/wasmEngine'
import { useWorkspaceFiles } from '../../workspace/store'

export interface NativeResultEntry {
  name: string
  id: string
}

/** Screens that produce or display OpenVSP `ResultsMgr` datasets. */
const RESULTS_SCREEN_HINTS: Array<{ match: RegExp; preferred: string[] }> = [
  { match: /VSPAERO\s*Plot|VSPAERO|Results\s*Manager\s*-\s*VSPAERO/i, preferred: ['VSPAERO_Polar', 'VSPAERO_History', 'VSPAERO_Load', 'VSPAERO_Stab', 'VSPAERO_Wrapper'] },
  { match: /Comp\s*Geom/i, preferred: ['Comp_Geom'] },
  { match: /Parasite\s*Drag/i, preferred: ['ParasiteDrag'] },
  { match: /Wave\s*Drag/i, preferred: ['WaveDrag'] },
  { match: /Mass\s*Prop/i, preferred: ['Mass_Props'] },
  { match: /Degen\s*Geom/i, preferred: ['DegenGeom'] },
  { match: /Planar\s*Slice/i, preferred: ['Planar_Slice'] },
  { match: /Projected\s*Area|Projection/i, preferred: ['Projection'] },
  { match: /Results\s*Viewer|Results\s*Manager/i, preferred: [] },
]

export function isNativeResultsScreen(screen?: string, title?: string): boolean {
  const probe = `${screen ?? ''} ${title ?? ''}`
  return RESULTS_SCREEN_HINTS.some((h) => h.match.test(probe))
}

export function preferredResultsForScreen(screen?: string, title?: string): string[] {
  const probe = `${screen ?? ''} ${title ?? ''}`
  for (const hint of RESULTS_SCREEN_HINTS) {
    if (hint.match.test(probe)) return hint.preferred
  }
  return []
}

function cleanFileStem(name: string): string {
  const cleaned = name.replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^[._-]+|[._-]+$/g, '')
  return cleaned || 'openvsp_results'
}

function triggerCsvDownload(bytes: Uint8Array<ArrayBuffer>, filename: string) {
  const blob = new Blob([bytes], { type: 'text/csv;charset=utf-8' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = filename
  a.click()
  window.setTimeout(() => URL.revokeObjectURL(url), 4000)
}

/** List every distinct result name currently in live `ResultsMgr` along with its latest ID. */
export async function listNativeResults(screen?: string, title?: string): Promise<NativeResultEntry[]> {
  const names = await api.resultsNames()
  const unique = Array.from(new Set(names.filter(Boolean)))
  const preferred = preferredResultsForScreen(screen, title)
  unique.sort((a, b) => {
    const ia = preferred.indexOf(a)
    const ib = preferred.indexOf(b)
    if (ia >= 0 && ib >= 0) return ia - ib
    if (ia >= 0) return -1
    if (ib >= 0) return 1
    return a.localeCompare(b)
  })
  const entries: NativeResultEntry[] = []
  for (const name of unique) {
    const id = await api.latestResultId(name).catch(() => '')
    if (id) entries.push({ name, id })
  }
  return entries
}

/**
 * Invoke native OpenVSP `WriteResultsCSVFile(resId, path)` and trigger browser download.
 * When `saveToWorkspace` is true, persists the CSV under `/work/<name>.csv` as well.
 */
export async function exportNativeResultCsv(
  entry: NativeResultEntry,
  saveToWorkspace = false,
): Promise<{ filename: string; bytes: number; workspacePath?: string }> {
  const filename = `${cleanFileStem(entry.name)}.csv`
  const enginePath = saveToWorkspace ? `/work/${filename}` : `/tmp/webvsp_csv_${Date.now()}_${filename}`
  await api.exportResultsCsv(entry.id, enginePath)
  let raw: Uint8Array
  if (saveToWorkspace) {
    raw = await readEngineFile(enginePath)
    await persistWorkspaceNow().catch(() => {})
    void useWorkspaceFiles.getState().refresh(true)
  } else {
    const fs = await workspaceEngineFs()
    try {
      raw = fs.readFile(enginePath)
    } finally {
      try {
        fs.unlink(enginePath)
      } catch {
        /* ignore */
      }
    }
  }
  const bytes = new Uint8Array(raw.buffer.slice(raw.byteOffset, raw.byteOffset + raw.byteLength) as ArrayBuffer)
  if (bytes.byteLength === 0) {
    throw new Error(`OpenVSP WriteResultsCSVFile produced an empty CSV for ${entry.name}`)
  }
  triggerCsvDownload(bytes, filename)
  return {
    filename,
    bytes: bytes.byteLength,
    workspacePath: saveToWorkspace ? enginePath : undefined,
  }
}
