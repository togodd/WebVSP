/**
 * Compact popover button mounted on native OpenVSP analysis/results windows
 * (both docked in FltkInspectorHost and floating in FloatingWindow) to export
 * live `ResultsMgr` datasets via native `vsp::WriteResultsCSVFile`.
 */
import { useState } from 'react'
import { Button, Popover } from '../../design-system/primitives'
import { useT } from '../../i18n'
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
  const t = useT()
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
        t('inspector.csvExported', {
          filename: res.filename,
          bytes: res.bytes.toLocaleString(),
        }),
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
          title={t('inspector.csvBtnTitle')}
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
            {t('inspector.csvTitle')}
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
          <span>{t('inspector.csvSaveToWork')}</span>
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
            {t('inspector.csvReading')}
          </div>
        ) : entries.length === 0 ? (
          <div style={{ color: 'var(--text-muted)', fontSize: 11, lineHeight: 1.5 }}>
            {t('inspector.csvEmpty')}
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
