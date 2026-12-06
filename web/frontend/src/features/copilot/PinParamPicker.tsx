/**
 * Minimalist PinParamPicker:
 * Clean lock-icon trigger inside the Composer toolbar that opens a viewport-safe
 * Portal Popover above the composer to lock ANY native OpenVSP parameter.
 */
import { useEffect, useState } from 'react'
import { agentGeometryInspectV1 } from '../../api/wasmEngine'
import { Popover } from '../../design-system/primitives'
import { pinKey, useRelayStore } from '../../domain/relay/relayStore'
import { geomTypeLabel, useLocale } from '../../i18n'
import { useStore } from '../../store'

interface NativeParmItem {
  id: string
  name: string
  group: string
  value: number
}

const encoder = new TextEncoder()
const packet = (fields: string[]) =>
  `${fields.length};${fields.map((f) => `${encoder.encode(f).length}:${f}`).join('')}`

const DEFAULT_PINNABLE = [
  'TotalSpan', 'TotalArea', 'TotalAR', 'TotalChord', 'MAC',
  'Sweep', 'Dihedral', 'Twist', 'Root_Chord', 'Tip_Chord', 'ThickChord',
  'Length', 'Diameter', 'X_Rel_Location', 'Y_Rel_Location', 'Z_Rel_Location',
]

export function PinParamPicker() {
  const zh = useLocale((s) => s.locale === 'zh')
  const tree = useStore((s) => s.tree)
  const selectedId = useStore((s) => s.selectedId)
  const geomsById = useStore((s) => s.geomsById)
  const pinned = useRelayStore((s) => s.pinned)
  const togglePin = useRelayStore((s) => s.togglePin)

  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [loading, setLoading] = useState(false)
  const [items, setItems] = useState<NativeParmItem[]>([])

  const targetGeomId = selectedId ?? tree?.active?.[0] ?? tree?.geoms?.[0]?.id ?? null
  const targetGeom = targetGeomId ? geomsById[targetGeomId] : null
  const pinCount = Object.keys(pinned).length

  useEffect(() => {
    if (!open || !targetGeomId) return
    let active = true
    setLoading(true)
    const payload = packet([
      'none', '', '', '0', '1', '0', '',
      String(DEFAULT_PINNABLE.length), ...DEFAULT_PINNABLE, '0',
    ])
    void agentGeometryInspectV1(targetGeomId, payload)
      .then((raw) => {
        if (!active) return
        const reply = raw as {
          parameters?: Array<{ id?: unknown; name?: unknown; group?: unknown; value?: unknown }>
        }
        const seen = new Set<string>()
        const next: NativeParmItem[] = []
        for (const p of reply?.parameters ?? []) {
          if (typeof p.name !== 'string' || typeof p.value !== 'number' || !Number.isFinite(p.value)) continue
          if (seen.has(p.name)) continue
          seen.add(p.name)
          next.push({
            id: typeof p.id === 'string' ? p.id : '',
            name: p.name,
            group: typeof p.group === 'string' ? p.group : '',
            value: Number(p.value.toPrecision(5)),
          })
        }
        setItems(next)
      })
      .catch(() => {
        if (active) setItems([])
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [open, targetGeomId])

  const filtered = query.trim()
    ? items.filter((it) => it.name.toLowerCase().includes(query.trim().toLowerCase()))
    : items

  return (
    <Popover
      open={open}
      onOpenChange={setOpen}
      align="left"
      side="top"
      trigger={
        <button
          type="button"
          className={`composer-tool-btn${pinCount > 0 ? ' has-badge' : ''}`}
          disabled={!targetGeom}
          title={
            targetGeom
              ? zh
                ? `锁定 ${targetGeom.name} 参数（禁止 AI 修改）`
                : `Pin ${targetGeom.name} parameter (prevent AI edits)`
              : zh
                ? '请先在左侧选择部件'
                : 'Select a component first'
          }
          aria-label={zh ? '锁定参数' : 'Pin parameter'}
          data-testid="pin-param-picker-btn"
        >
          <svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.45" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <rect x="3.5" y="7.2" width="9" height="6.8" rx="1.5" />
            <path d="M5.5 7.2V5a2.5 2.5 0 0 1 5 0v2.2" />
          </svg>
          {pinCount > 0 && <span className="composer-tool-count">{pinCount}</span>}
        </button>
      }
    >
      <div className="pin-picker">
        <div className="pin-picker-head">
          <span>
            {targetGeom
              ? `${targetGeom.name} (${geomTypeLabel(targetGeom.type, zh)})`
              : zh
                ? '锁定参数'
                : 'Pin Parameter'}
          </span>
        </div>
        <input
          className="pin-picker-input"
          autoFocus
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={zh ? '过滤参数名…' : 'Filter parameters…'}
        />
        <div className="pin-picker-list">
          {loading ? (
            <div className="outliner-empty">{zh ? '读取原生参数…' : 'Reading parameters…'}</div>
          ) : filtered.length === 0 ? (
            <div className="outliner-empty">{zh ? '无可用参数' : 'No parameters found'}</div>
          ) : (
            filtered.map((item) => {
              const key = pinKey(targetGeomId!, item.name)
              const isPinned = Boolean(pinned[key])
              return (
                <button
                  key={item.name}
                  type="button"
                  className={`pin-picker-row${isPinned ? ' is-pinned' : ''}`}
                  onClick={() =>
                    togglePin({
                      geom_id: targetGeomId!,
                      geom_name: targetGeom!.name,
                      group: item.group,
                      parm: item.name,
                      parm_id: item.id || undefined,
                      value: item.value,
                    })
                  }
                >
                  <span>
                    {isPinned ? '🔒 ' : ''}
                    {item.name}
                  </span>
                  <span className="pin-picker-val">{item.value}</span>
                </button>
              )
            })
          )}
        </div>
      </div>
    </Popover>
  )
}
