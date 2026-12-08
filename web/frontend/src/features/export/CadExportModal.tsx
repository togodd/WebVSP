import { useEffect, useRef, useState } from 'react'
import { useAgent } from '../../agent/store'
import { Button, StatusPill } from '../../design-system/primitives'
import { useUnitStore } from '../../domain/units/unitSystem'
import { useLocale } from '../../i18n'
import { useLayoutStore } from '../../shell/layoutStore'
import { nextTaskId, useTaskStore } from '../../shell/taskStore'
import { useStore } from '../../store'
import {
  DEFAULT_CAD_EXPORT_OPTIONS,
  runCadExport,
  type CadExportFormat,
  type CadExportOptions,
  type CadExportResult,
  type CadLabelDelim,
  type CadLengthUnit,
  type StepRepresentation,
} from './cadExportClient'

const FORMAT_OPTIONS: Array<{
  id: CadExportFormat
  labelZh: string
  labelEn: string
  hintZh: string
  hintEn: string
  needsNative?: boolean
}> = [
  {
    id: 'step',
    labelZh: 'STEP AP203 曲面 (.stp)',
    labelEn: 'STEP AP203 Untrimmed (.stp)',
    hintZh: 'ISO-10303-21 NURBS 曲面，兼容 CATIA / NX / SolidWorks / ANSYS',
    hintEn: 'ISO-10303-21 NURBS surfaces for CATIA / NX / SolidWorks / ANSYS',
    needsNative: true,
  },
  {
    id: 'step_stitch',
    labelZh: 'STEP AP203 裁剪缝合 (.stp)',
    labelEn: 'STEP AP203 Split & Stitch (.stp)',
    hintZh: '裁剪求交并缝合为封闭 B-Rep 实体或流形壳体',
    hintEn: 'Intersected & stitched watertight B-Rep solid or manifold shell',
    needsNative: true,
  },
  {
    id: 'iges',
    labelZh: 'IGES 曲面 (.igs)',
    labelEn: 'IGES Untrimmed (.igs)',
    hintZh: '经典 NURBS 曲面格式，Sidecar 离线时可自动回退浏览器 WASM',
    hintEn: 'Classic NURBS surfaces; falls back to browser WASM offline',
  },
  {
    id: 'iges_stitch',
    labelZh: 'IGES 裁剪缝合 (.igs)',
    labelEn: 'IGES Split & Stitch (.igs)',
    hintZh: '裁剪求交后的 IGES 曲面（支持 WASM 回退）',
    hintEn: 'Trimmed intersected IGES surfaces (WASM fallback supported)',
  },
  {
    id: 'stl',
    labelZh: 'STL 三角网格 (.stl)',
    labelEn: 'STL Triangle Mesh (.stl)',
    hintZh: '适用于快速原型、3D 打印或表面网格交接',
    hintEn: 'Triangle surface mesh for prototyping and CFD surface handoff',
  },
  {
    id: 'degen_geom',
    labelZh: 'DegenGeom 退化几何 (.csv / .m)',
    labelEn: 'DegenGeom (.csv / .m)',
    hintZh: '升力面/翼肋/盒段退化几何表，供气动与结构下游分析',
    hintEn: 'Degenerate plate/stick/surface representation for aero/struct tools',
  },
]

export function CadExportModal() {
  const open = useLayoutStore((s) => s.cadExportOpen)
  const setOpen = useLayoutStore((s) => s.setCadExportOpen)
  const zh = useLocale((s) => s.locale === 'zh')
  const tree = useStore((s) => s.tree)
  const unitSystem = useUnitStore((s) => s.system)
  const nativeWorker = useAgent((s) => s.nativeWorker)
  const refreshHealth = useAgent((s) => s.refreshHealth)

  const [sourceKind, setSourceKind] = useState<'live' | 'offline_file'>('live')
  const [offlineFile, setOfflineFile] = useState<File | null>(null)
  const [format, setFormat] = useState<CadExportFormat>('step')
  const [geomSet, setGeomSet] = useState<number>(0)
  const [fileStem, setFileStem] = useState<string>('')
  const [options, setOptions] = useState<CadExportOptions>(() => ({
    ...DEFAULT_CAD_EXPORT_OPTIONS,
    len_unit: unitSystem === 'imperial' ? 'ft' : 'm',
  }))
  const [saveToWorkspace, setSaveToWorkspace] = useState<boolean>(false)
  const [busy, setBusy] = useState(false)
  const [elapsedSec, setElapsedSec] = useState(0)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<CadExportResult | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  const defaultStem =
    (tree?.fileName || 'aircraft').split(/[\\/]/).pop()?.replace(/\.vsp3$/i, '') || 'aircraft'

  useEffect(() => {
    if (!open) return
    setError(null)
    setResult(null)
    setOptions((prev) => ({
      ...prev,
      len_unit: unitSystem === 'imperial' ? 'ft' : 'm',
    }))
    void refreshHealth()
  }, [open, unitSystem, refreshHealth])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) setOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, busy, setOpen])

  useEffect(() => {
    if (!busy) {
      setElapsedSec(0)
      return
    }
    const start = Date.now()
    const timer = window.setInterval(() => setElapsedSec(Math.floor((Date.now() - start) / 1000)), 500)
    return () => window.clearInterval(timer)
  }, [busy])

  if (!open) return null

  const effectiveStem = fileStem || defaultStem

  const nativeReady = Boolean(nativeWorker?.healthy)
  const stepReady = Boolean(nativeWorker?.healthy && nativeWorker?.step_export)
  const isStep = format === 'step' || format === 'step_stitch'
  const isNurbs = format === 'step' || format === 'step_stitch' || format === 'iges' || format === 'iges_stitch'
  const isStitch = format === 'step_stitch' || format === 'iges_stitch'

  const updateOpt = <K extends keyof CadExportOptions>(key: K, val: CadExportOptions[K]) => {
    setOptions((prev) => ({ ...prev, [key]: val }))
  }

  const handleExport = async () => {
    setError(null)
    setResult(null)
    if (sourceKind === 'offline_file' && !offlineFile) {
      setError(zh ? '请先选择一个本地 .vsp3 文件。' : 'Select a local .vsp3 file first.')
      return
    }
    const controller = new AbortController()
    abortRef.current = controller
    const taskId = nextTaskId('cad_export')
    useTaskStore.getState().startTask({
      id: taskId,
      kind: 'cad_export',
      label: zh ? `导出 ${format.toUpperCase()}` : `Export ${format.toUpperCase()}`,
      cancel: () => controller.abort(),
    })
    setBusy(true)
    try {
      const res = await runCadExport({
        source:
          sourceKind === 'live'
            ? { kind: 'live' }
            : { kind: 'offline_file', file: offlineFile! },
        format,
        set: geomSet,
        fileStem: effectiveStem,
        options,
        saveToWorkspace,
        zh,
        signal: controller.signal,
      })
      setResult(res)
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        setError(zh ? '导出已取消。' : 'Export cancelled.')
      } else {
        setError(err instanceof Error ? err.message : String(err))
      }
    } finally {
      abortRef.current = null
      useTaskStore.getState().finishTask(taskId)
      setBusy(false)
    }
  }

  return (
    <div className="studio-modal-backdrop" onPointerDown={() => !busy && setOpen(false)}>
      <div
        className="studio-modal"
        role="dialog"
        aria-modal="true"
        aria-label={zh ? 'CAD 与工程文件导出' : 'CAD & Engineering Export'}
        data-testid="cad-export-modal"
        style={{ width: 'min(640px, 94vw)' }}
        onPointerDown={(e) => e.stopPropagation()}
      >
        <div className="studio-modal-head">
          <h2>{zh ? '导出 CAD / 工程文件' : 'Export CAD / Engineering File'}</h2>
          <Button variant="ghost" size="xs" iconOnly disabled={busy} onClick={() => setOpen(false)}>
            ✕
          </Button>
        </div>

        <div className="studio-modal-body" style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {/* Native Worker capability status */}
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 8,
              padding: '8px 10px',
              borderRadius: 6,
              background: 'var(--bg-elevated, rgba(255,255,255,0.04))',
              border: '1px solid var(--border-subtle, rgba(255,255,255,0.08))',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <StatusPill tone={stepReady ? 'ok' : nativeReady ? 'warn' : 'neutral'} testId="cad-export-worker-pill">
                {stepReady
                  ? zh
                    ? `Native Sidecar 就绪 · STEP AP203 (${nativeWorker?.openmp_threads ?? '?'}T)`
                    : `Native Sidecar Ready · STEP AP203 (${nativeWorker?.openmp_threads ?? '?'}T)`
                  : nativeReady
                    ? zh
                      ? 'Native Sidecar 就绪（未编译 STEP）'
                      : 'Native Sidecar Ready (No STEP)'
                    : zh
                      ? 'Sidecar 离线 · 浏览器 WASM 模式'
                      : 'Sidecar Offline · Browser WASM'}
              </StatusPill>
            </div>
            <Button variant="ghost" size="xs" disabled={busy} onClick={() => void refreshHealth()}>
              {zh ? '刷新状态' : 'Refresh'}
            </Button>
          </div>

          {/* Model Source */}
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 8 }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
              <input
                type="radio"
                name="cad-source"
                checked={sourceKind === 'live'}
                onChange={() => setSourceKind('live')}
              />
              <span>{zh ? '当前打开的模型' : 'Current live model'}</span>
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
              <input
                type="radio"
                name="cad-source"
                checked={sourceKind === 'offline_file'}
                onChange={() => setSourceKind('offline_file')}
              />
              <span>{zh ? '离线 .vsp3 文件（大模型直传）' : 'Offline .vsp3 (large model)'}</span>
            </label>
          </div>

          {sourceKind === 'offline_file' && (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <input
                type="file"
                accept=".vsp3"
                data-testid="cad-export-offline-file"
                onChange={(e) => {
                  const f = e.target.files?.[0] ?? null
                  setOfflineFile(f)
                  if (f) setFileStem(f.name.replace(/\.vsp3$/i, ''))
                }}
              />
              <small style={{ color: 'var(--text-muted)' }}>
                {zh
                  ? '超过浏览器 1.5 GB 内存上限的大模型可通过 Native Sidecar 离线导出，不支持浏览器内交互编辑。'
                  : 'Models exceeding the 1.5 GB browser WASM ceiling are exported offline via the native sidecar (interactive in-browser editing is unsupported for oversized models).'}
              </small>
            </div>
          )}

          {/* Format, Filename, Set */}
          <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr 1fr', gap: 8 }}>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <span>{zh ? '导出格式' : 'Format'}</span>
              <select
                value={format}
                data-testid="cad-export-format"
                onChange={(e) => setFormat(e.target.value as CadExportFormat)}
              >
                {FORMAT_OPTIONS.map((item) => (
                  <option key={item.id} value={item.id}>
                    {zh ? item.labelZh : item.labelEn}
                  </option>
                ))}
              </select>
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <span>{zh ? '文件名' : 'File name'}</span>
              <input
                type="text"
                value={fileStem}
                data-testid="cad-export-stem"
                onChange={(e) => setFileStem(e.target.value)}
                placeholder={defaultStem}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <span>{zh ? '几何集合 (Set)' : 'Geometry Set'}</span>
              <select
                value={geomSet}
                data-testid="cad-export-set"
                onChange={(e) => setGeomSet(Number(e.target.value))}
              >
                <option value={0}>{zh ? '0 · 全部 (All)' : '0 · All'}</option>
                <option value={1}>{zh ? '1 · 当前显示 (Shown)' : '1 · Shown'}</option>
                <option value={3}>{zh ? '3 · Set 0' : '3 · Set 0'}</option>
                <option value={4}>{zh ? '4 · Set 1' : '4 · Set 1'}</option>
              </select>
            </label>
          </div>

          <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
            {(() => {
              const cur = FORMAT_OPTIONS.find((f) => f.id === format)
              return cur ? (zh ? cur.hintZh : cur.hintEn) : ''
            })()}
          </div>

          {isStep && !stepReady && (
            <div className="files-banner is-error" role="alert">
              {zh
                ? '当前未检测到支持 STEP 的 Native Sidecar，导出 STEP 将失败。请启动默认 docker compose 栈中的 vsp-worker，或改选 IGES / STL / DegenGeom。'
                : 'No STEP-capable native vsp-worker detected. Start vsp-worker via docker compose or pick IGES / STL / DegenGeom for browser WASM export.'}
            </div>
          )}

          {/* Format-specific CAD options */}
          {isNurbs && (
            <fieldset
              style={{
                border: '1px solid var(--border-subtle, rgba(255,255,255,0.1))',
                borderRadius: 6,
                padding: '10px 12px',
                display: 'flex',
                flexDirection: 'column',
                gap: 8,
              }}
            >
              <legend style={{ padding: '0 6px', fontSize: 12, color: 'var(--text-muted)' }}>
                {zh ? '单位、曲面拆分与命名选项' : 'Units, Surface Splitting & Labels'}
              </legend>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 8 }}>
                <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span>{zh ? '长度单位' : 'Length Unit'}</span>
                  <select
                    value={options.len_unit}
                    data-testid="cad-export-unit"
                    onChange={(e) => updateOpt('len_unit', e.target.value as CadLengthUnit)}
                  >
                    <option value="mm">mm</option>
                    <option value="cm">cm</option>
                    <option value="m">m (SI)</option>
                    <option value="in">in</option>
                    <option value="ft">ft</option>
                    <option value="yd">yd</option>
                  </select>
                </label>
                {isStep && (
                  <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                    <span>{zh ? '公差 (Tolerance)' : 'Tolerance'}</span>
                    <input
                      type="number"
                      step="any"
                      value={options.tolerance}
                      onChange={(e) => updateOpt('tolerance', Number(e.target.value) || 1e-6)}
                    />
                  </label>
                )}
                {format === 'step_stitch' && (
                  <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                    <span>{zh ? 'STEP 拓扑表达' : 'Representation'}</span>
                    <select
                      value={options.step_representation}
                      onChange={(e) => updateOpt('step_representation', e.target.value as StepRepresentation)}
                    >
                      <option value="brep">{zh ? 'B-Rep 实体 (Solid)' : 'B-Rep Solid'}</option>
                      <option value="shell">{zh ? '流形壳体 (Shell)' : 'Manifold Shell'}</option>
                    </select>
                  </label>
                )}
                <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span>{zh ? '命名分隔符' : 'Label Delimiter'}</span>
                  <select
                    value={options.label_delim}
                    onChange={(e) => updateOpt('label_delim', e.target.value as CadLabelDelim)}
                  >
                    <option value="comma">, (Comma)</option>
                    <option value="underscore">_ (Underscore)</option>
                    <option value="space">Space</option>
                    <option value="none">None</option>
                  </select>
                </label>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 6, fontSize: 12 }}>
                {!isStitch && (
                  <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <input
                      type="checkbox"
                      checked={options.split_surfs}
                      onChange={(e) => updateOpt('split_surfs', e.target.checked)}
                    />
                    <span>{zh ? '拆分 U/W 曲面' : 'Split Surfaces'}</span>
                  </label>
                )}
                {!isStitch && (
                  <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <input
                      type="checkbox"
                      checked={options.split_subsurfs}
                      onChange={(e) => updateOpt('split_subsurfs', e.target.checked)}
                    />
                    <span>{zh ? '拆分 SubSurface' : 'Split SubSurfaces'}</span>
                  </label>
                )}
                {format === 'step' && (
                  <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <input
                      type="checkbox"
                      checked={options.merge_points}
                      onChange={(e) => updateOpt('merge_points', e.target.checked)}
                    />
                    <span>{zh ? '合并重合点' : 'Merge Points'}</span>
                  </label>
                )}
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={options.to_cubic}
                    onChange={(e) => updateOpt('to_cubic', e.target.checked)}
                  />
                  <span>{zh ? '降阶为三次曲面' : 'Demote to Cubic'}</span>
                </label>
                {!isStitch && (
                  <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <input
                      type="checkbox"
                      checked={options.trim_te}
                      onChange={(e) => updateOpt('trim_te', e.target.checked)}
                    />
                    <span>{zh ? '修剪钝后缘 (Trim TE)' : 'Trim TE'}</span>
                  </label>
                )}
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={options.label_name}
                    onChange={(e) => updateOpt('label_name', e.target.checked)}
                  />
                  <span>{zh ? '写入部件名' : 'Label Name'}</span>
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={options.label_id}
                    onChange={(e) => updateOpt('label_id', e.target.checked)}
                  />
                  <span>{zh ? '写入 Geom ID' : 'Label ID'}</span>
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={options.label_surf_no}
                    onChange={(e) => updateOpt('label_surf_no', e.target.checked)}
                  />
                  <span>{zh ? '写入面序号' : 'Label Surf#'}</span>
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={options.label_split_no}
                    onChange={(e) => updateOpt('label_split_no', e.target.checked)}
                  />
                  <span>{zh ? '写入拆分层号' : 'Label Split#'}</span>
                </label>
              </div>
            </fieldset>
          )}

          {format === 'stl' && (
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 13 }}>
              <input
                type="checkbox"
                checked={options.multi_solid}
                onChange={(e) => updateOpt('multi_solid', e.target.checked)}
              />
              <span>{zh ? '按部件标签输出 Multi-Solid STL' : 'Tagged Multi-Solid STL'}</span>
            </label>
          )}

          {format === 'degen_geom' && (
            <div style={{ display: 'flex', gap: 16, fontSize: 13 }}>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <input
                  type="checkbox"
                  checked={options.write_csv}
                  onChange={(e) => updateOpt('write_csv', e.target.checked)}
                />
                <span>{zh ? '输出 CSV 表 (.csv)' : 'Write CSV (.csv)'}</span>
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <input
                  type="checkbox"
                  checked={options.write_m}
                  onChange={(e) => updateOpt('write_m', e.target.checked)}
                />
                <span>{zh ? '输出 MATLAB 脚本 (.m)' : 'Write MATLAB (.m)'}</span>
              </label>
            </div>
          )}

          <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, color: 'var(--text-muted)' }}>
            <input
              type="checkbox"
              checked={saveToWorkspace}
              onChange={(e) => setSaveToWorkspace(e.target.checked)}
            />
            <span>{zh ? '同时保存副本到浏览器 /work 工作区' : 'Also save a copy in browser /work workspace'}</span>
          </label>

          {error && (
            <div className="files-banner is-error" role="alert" data-testid="cad-export-error">
              {error}
            </div>
          )}

          {result && (
            <div className="files-banner" role="status" data-testid="cad-export-success">
              <strong>{result.filename}</strong> ({(result.sizeBytes / 1024).toFixed(1)} KiB) ·{' '}
              {result.engine === 'native_worker'
                ? zh
                  ? 'Native OpenVSP Sidecar 导出完成'
                  : 'Exported via Native Sidecar'
                : zh
                  ? 'Sidecar 不可用，已自动回退浏览器 WASM 导出'
                  : 'Sidecar unavailable; fell back to browser WASM'}
              {result.summary && typeof result.summary.surface_count === 'number'
                ? ` · ${result.summary.surface_count} NURBS`
                : ''}
              {result.sha256 ? ` · sha256:${result.sha256.slice(0, 12)}` : ''}
            </div>
          )}

          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 4 }}>
            {busy && (
              <Button
                variant="ghost"
                size="sm"
                data-testid="cad-export-cancel"
                onClick={() => abortRef.current?.abort()}
              >
                {zh ? `取消 (${elapsedSec}s)` : `Cancel (${elapsedSec}s)`}
              </Button>
            )}
            <Button variant="ghost" size="sm" disabled={busy} onClick={() => setOpen(false)}>
              {zh ? '关闭' : 'Close'}
            </Button>
            <Button
              variant="accent"
              size="sm"
              disabled={busy}
              data-testid="cad-export-submit"
              onClick={() => void handleExport()}
            >
              {busy
                ? zh
                  ? `正在导出… (${elapsedSec}s)`
                  : `Exporting… (${elapsedSec}s)`
                : zh
                  ? '导出并下载'
                  : 'Export & Download'}
            </Button>
          </div>
        </div>
      </div>
    </div>
  )
}
