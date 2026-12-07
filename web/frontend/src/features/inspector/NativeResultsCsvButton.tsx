/**
 * Compact popover button mounted on native OpenVSP analysis/results windows
 * (both docked in FltkInspectorHost and floating in FloatingWindow) to export
 * live `ResultsMgr` datasets via native `vsp::WriteResultsCSVFile`.
 */
import { useState } from 'react'
import { Button, Popover } from '../../design-system/primitives'
import { useLocale } from '../../i18n'
import {
  exportNativeResultCsv,
  listNativeResults,
  type NativeResultEntry,
} from './nativeResultsCsv'

export function NativeResultsCsvButton({
  screen,
  title,
  compact = false,
}: {
  screen?: string
  title?: string
  compact?: boolean
}) {
  const zh = useLocale((s) => s.locale === 'zh')
  const [open, setOpen] = useState(false)
  const [loading, setLoading] = useState(false)
  const [entries, setEntries] = useState<NativeResultEntry[]>([])
  const [saveToWork, setSaveToWork] = useState(false)
  const [status, setStatus] = useState('')
  const [error, setError] = useState('')

  const refresh = async () => {
    setLoading(true)
    setError('')
    setStatus('')
    try {
      const list = await listNativeResults(screen, title)
      setEntries(list)
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setLoading(false)
    }
  }

  const handleExport = async (entry: NativeResultEntry) => {
    setLoading(true)
    setError('')
    setStatus('')
    try {
      const res = await exportNativeResultCsv(entry, saveToWork)
      setStatus(
        zh
          ? `已导出 ${res.filename} (${res.bytes.toLocaleString()} B)`
          : `Exported ${res.filename} (${res.bytes.toLocaleString()} B)`,
      )
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err))
    } finally {
      setLoading(false)
    }
  }

  return (
    <Popover
      open={open}
      onOpenChange={(next) => {
        setOpen(next)
        if (next) void refresh()
      }}
      align="right"
      trigger={
        <Button
          variant="ghost"
          size="xs"
          data-testid="native-results-csv-btn"
          title={
            zh
              ? '通过原生 OpenVSP WriteResultsCSVFile 导出结果 CSV'
              : 'Export native OpenVSP ResultsMgr data as CSV'
          }
          style={compact ? { padding: '0 6px', height: 20, fontSize: 10 } : undefined}
        >
          CSV ↓
        </Button>
      }
    >
      <div
        data-testid="native-results-csv-popover"
        style={{
          width: 268,
          padding: 10,
          display: 'flex',
          flexDirection: 'column',
          gap: 8,
          fontSize: 12,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
          <strong style={{ fontSize: 11.5 }}>
            {zh ? '原生结果 CSV 导出' : 'Native Results CSV'}
          </strong>
          <Button variant="ghost" size="xs" disabled={loading} onClick={() => void refresh()}>
            ↻
          </Button>
        </div>

        <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 11, cursor: 'pointer' }}>
          <input
            type="checkbox"
            checked={saveToWork}
            onChange={(e) => setSaveToWork(e.target.checked)}
          />
          <span>{zh ? '同时保存到 /work 工作区' : 'Also save into /work workspace'}</span>
        </label>

        {error && (
          <div className="files-banner is-error" role="alert" data-testid="native-csv-error">
            {error}
          </div>
        )}
        {status && (
          <div className="files-banner" role="status" data-testid="native-csv-status">
            {status}
          </div>
        )}

        {loading && entries.length === 0 ? (
          <div style={{ color: 'var(--text-muted)', fontSize: 11 }}>
            {zh ? '正在读取 ResultsMgr…' : 'Reading ResultsMgr…'}
          </div>
        ) : entries.length === 0 ? (
          <div style={{ color: 'var(--text-muted)', fontSize: 11, lineHeight: 1.5 }}>
            {zh
              ? '当前尚无原生 ResultsMgr 结果。请先在 OpenVSP 分析界面（CompGeom / VSPAERO / ParasiteDrag 等）执行一次计算。'
              : 'No native ResultsMgr results yet. Run an OpenVSP analysis (CompGeom, VSPAERO, ParasiteDrag, etc.) first.'}
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4, maxHeight: 220, overflowY: 'auto' }}>
            {entries.map((entry) => (
              <div
                key={entry.id}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 6,
                  padding: '4px 6px',
                  borderRadius: 4,
                  background: 'rgba(255,255,255,0.04)',
                }}
              >
                <span
                  title={`${entry.name} (${entry.id})`}
                  style={{
                    fontFamily: 'var(--font-mono)',
                    fontSize: 11,
                    overflow: 'hidden',
                    textOverflow: 'ellipsis',
                    whiteSpace: 'nowrap',
                  }}
                >
                  {entry.name}
                </span>
                <Button
                  variant="subtle"
                  size="xs"
                  disabled={loading}
                  data-testid={`native-csv-export-${entry.name}`}
                  onClick={() => void handleExport(entry)}
                >
                  CSV
                </Button>
              </div>
            ))}
          </div>
        )}
      </div>
    </Popover>
  )
}
