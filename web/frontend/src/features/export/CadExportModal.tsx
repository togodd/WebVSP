import { useEffect, useRef, useState } from 'react'
import { useAgent } from '../../agent/store'
import { Button, StatusPill } from '../../design-system/primitives'
import { useUnitStore } from '../../domain/units/unitSystem'
import { useLocale, useT, type I18nKey } from '../../i18n'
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
  labelKey: I18nKey
  hintKey: I18nKey
  needsNative?: boolean
}> = [
  {
    id: 'step',
    labelKey: 'export.fmtStepLabel',
    hintKey: 'export.fmtStepHint',
    needsNative: true,
  },
  {
    id: 'step_stitch',
    labelKey: 'export.fmtStepStitchLabel',
    hintKey: 'export.fmtStepStitchHint',
    needsNative: true,
  },
  {
    id: 'iges',
    labelKey: 'export.fmtIgesLabel',
    hintKey: 'export.fmtIgesHint',
  },
  {
    id: 'iges_stitch',
    labelKey: 'export.fmtIgesStitchLabel',
    hintKey: 'export.fmtIgesStitchHint',
  },
  {
    id: 'stl',
    labelKey: 'export.fmtStlLabel',
    hintKey: 'export.fmtStlHint',
  },
  {
    id: 'degen_geom',
    labelKey: 'export.fmtDegenGeomLabel',
    hintKey: 'export.fmtDegenGeomHint',
  },
]

export function CadExportModal() {
  const open = useLayoutStore((s) => s.cadExportOpen)
  const setOpen = useLayoutStore((s) => s.setCadExportOpen)
  if (!open) return null
  return <CadExportModalBody setOpen={setOpen} />
}

function CadExportModalBody({ setOpen }: { setOpen: (open: boolean) => void }) {
  const locale = useLocale((s) => s.locale)
  const t = useT()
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
  const [prevUnitSystem, setPrevUnitSystem] = useState(unitSystem)
  if (unitSystem !== prevUnitSystem) {
    setPrevUnitSystem(unitSystem)
    setOptions((prev) => ({ ...prev, len_unit: unitSystem === 'imperial' ? 'ft' : 'm' }))
  }
  const [saveToWorkspace, setSaveToWorkspace] = useState<boolean>(false)
  const [busy, setBusy] = useState(false)
  const [startedAt, setStartedAt] = useState<number | null>(null)
  const [nowMs, setNowMs] = useState(() => Date.now())
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<CadExportResult | null>(null)
  const abortRef = useRef<AbortController | null>(null)

  const defaultStem =
    (tree?.fileName || 'aircraft').split(/[\\/]/).pop()?.replace(/\.vsp3$/i, '') || 'aircraft'

  useEffect(() => {
    void refreshHealth()
  }, [refreshHealth])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) setOpen(false)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [busy, setOpen])

  useEffect(() => {
    if (!busy) return
    const timer = window.setInterval(() => setNowMs(Date.now()), 500)
    return () => window.clearInterval(timer)
  }, [busy])

  const elapsedSec = busy && startedAt !== null ? Math.max(0, Math.floor((nowMs - startedAt) / 1000)) : 0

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
      setError(t('export.errSelectOfflineFile'))
      return
    }
    const controller = new AbortController()
    abortRef.current = controller
    const taskId = nextTaskId('cad_export')
    useTaskStore.getState().startTask({
      id: taskId,
      kind: 'cad_export',
      label: t('export.taskLabel', { format: format.toUpperCase() }),
      cancel: () => controller.abort(),
    })
    const now = Date.now()
    setStartedAt(now)
    setNowMs(now)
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
        locale,
        signal: controller.signal,
      })
      setResult(res)
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        setError(t('export.cancelled'))
      } else {
        setError(err instanceof Error ? err.message : String(err))
      }
    } finally {
      abortRef.current = null
      useTaskStore.getState().finishTask(taskId)
      setBusy(false)
      setStartedAt(null)
    }
  }

  return (
    <div className="studio-modal-backdrop" onPointerDown={() => !busy && setOpen(false)}>
      <div
        className="studio-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t('export.modalAria')}
        data-testid="cad-export-modal"
        style={{ width: 'min(640px, 94vw)' }}
        onPointerDown={(e) => e.stopPropagation()}
      >
        <div className="studio-modal-head">
          <h2>{t('export.modalTitle')}</h2>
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
                  ? t('export.workerStepReady', { threads: nativeWorker?.openmp_threads ?? '?' })
                  : nativeReady
                    ? t('export.workerNoStep')
                    : t('export.workerOffline')}
              </StatusPill>
            </div>
            <Button variant="ghost" size="xs" disabled={busy} onClick={() => void refreshHealth()}>
              {t('export.refreshStatus')}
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
              <span>{t('export.sourceLive')}</span>
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
              <input
                type="radio"
                name="cad-source"
                checked={sourceKind === 'offline_file'}
                onChange={() => setSourceKind('offline_file')}
              />
              <span>{t('export.sourceOffline')}</span>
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
                {t('export.offlineHint')}
              </small>
            </div>
          )}

          {/* Format, Filename, Set */}
          <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr 1fr', gap: 8 }}>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <span>{t('export.formatLabel')}</span>
              <select
                value={format}
                data-testid="cad-export-format"
                onChange={(e) => setFormat(e.target.value as CadExportFormat)}
              >
                {FORMAT_OPTIONS.map((item) => (
                  <option key={item.id} value={item.id}>
                    {t(item.labelKey)}
                  </option>
                ))}
              </select>
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <span>{t('export.fileNameLabel')}</span>
              <input
                type="text"
                value={fileStem}
                data-testid="cad-export-stem"
                onChange={(e) => setFileStem(e.target.value)}
                placeholder={defaultStem}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
              <span>{t('export.geomSetLabel')}</span>
              <select
                value={geomSet}
                data-testid="cad-export-set"
                onChange={(e) => setGeomSet(Number(e.target.value))}
              >
                <option value={0}>{t('export.setAll')}</option>
                <option value={1}>{t('export.setShown')}</option>
                <option value={3}>3 · Set 0</option>
                <option value={4}>4 · Set 1</option>
              </select>
            </label>
          </div>

          <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
            {(() => {
              const cur = FORMAT_OPTIONS.find((f) => f.id === format)
              return cur ? t(cur.hintKey) : ''
            })()}
          </div>

          {isStep && !stepReady && (
            <div className="files-banner is-error" role="alert">
              {t('export.stepUnavailableWarn')}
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
                {t('export.nurbsLegend')}
              </legend>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 8 }}>
                <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span>{t('export.lengthUnit')}</span>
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
                    <span>{t('export.tolerance')}</span>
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
                    <span>{t('export.stepRep')}</span>
                    <select
                      value={options.step_representation}
                      onChange={(e) => updateOpt('step_representation', e.target.value as StepRepresentation)}
                    >
                      <option value="brep">{t('export.stepRepBrep')}</option>
                      <option value="shell">{t('export.stepRepShell')}</option>
                    </select>
                  </label>
                )}
                <label style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                  <span>{t('export.labelDelim')}</span>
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
                    <span>{t('export.splitSurfs')}</span>
                  </label>
                )}
                {!isStitch && (
                  <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <input
                      type="checkbox"
                      checked={options.split_subsurfs}
                      onChange={(e) => updateOpt('split_subsurfs', e.target.checked)}
                    />
                    <span>{t('export.splitSubSurfs')}</span>
                  </label>
                )}
                {format === 'step' && (
                  <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <input
                      type="checkbox"
                      checked={options.merge_points}
                      onChange={(e) => updateOpt('merge_points', e.target.checked)}
                    />
                    <span>{t('export.mergePoints')}</span>
                  </label>
                )}
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={options.to_cubic}
                    onChange={(e) => updateOpt('to_cubic', e.target.checked)}
                  />
                  <span>{t('export.toCubic')}</span>
                </label>
                {!isStitch && (
                  <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <input
                      type="checkbox"
                      checked={options.trim_te}
                      onChange={(e) => updateOpt('trim_te', e.target.checked)}
                    />
                    <span>{t('export.trimTe')}</span>
                  </label>
                )}
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={options.label_name}
                    onChange={(e) => updateOpt('label_name', e.target.checked)}
                  />
                  <span>{t('export.labelName')}</span>
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={options.label_id}
                    onChange={(e) => updateOpt('label_id', e.target.checked)}
                  />
                  <span>{t('export.labelId')}</span>
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={options.label_surf_no}
                    onChange={(e) => updateOpt('label_surf_no', e.target.checked)}
                  />
                  <span>{t('export.labelSurfNo')}</span>
                </label>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <input
                    type="checkbox"
                    checked={options.label_split_no}
                    onChange={(e) => updateOpt('label_split_no', e.target.checked)}
                  />
                  <span>{t('export.labelSplitNo')}</span>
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
              <span>{t('export.stlMultiSolid')}</span>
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
                <span>{t('export.degenWriteCsv')}</span>
              </label>
              <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                <input
                  type="checkbox"
                  checked={options.write_m}
                  onChange={(e) => updateOpt('write_m', e.target.checked)}
                />
                <span>{t('export.degenWriteM')}</span>
              </label>
            </div>
          )}

          <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, color: 'var(--text-muted)' }}>
            <input
              type="checkbox"
              checked={saveToWorkspace}
              onChange={(e) => setSaveToWorkspace(e.target.checked)}
            />
            <span>{t('export.saveToWorkspace')}</span>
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
                ? t('export.doneNative')
                : t('export.doneWasmFallback')}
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
                {t('export.cancelSec', { seconds: elapsedSec })}
              </Button>
            )}
            <Button variant="ghost" size="sm" disabled={busy} onClick={() => setOpen(false)}>
              {t('export.close')}
            </Button>
            <Button
              variant="accent"
              size="sm"
              disabled={busy}
              data-testid="cad-export-submit"
              onClick={() => void handleExport()}
            >
              {busy
                ? t('export.exportingSec', { seconds: elapsedSec })
                : t('export.submit')}
            </Button>
          </div>
        </div>
      </div>
    </div>
  )
}
