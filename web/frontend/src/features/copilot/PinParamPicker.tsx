/**
 * Dynamic Full-Parameter PinParamPicker (E3):
 * - Discovers native OpenVSP parameters for the selected geometry in ONE batched
 *   `agentGeometryInspectV1` RPC (replacing 300-600 per-parm RPCs).
 * - Disambiguates multi-section parameters using real OpenVSP section indices from
 *   the engine's own `sections` container map, never fabricating synthetic `${group}_${n}`.
 * - Caches on `(geomId, tree.rev, query)` so slider/value ticks do not nuke the cache;
 *   when engine parameter output is truncated, debounced search queries the engine directly.
 */
import { useEffect, useMemo, useState } from 'react'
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
  dupHint?: string
}

interface InspectCacheEntry {
  items: NativeParmItem[]
  truncated: boolean
}

const encoder = new TextEncoder()
const packet = (fields: string[]) =>
  `${fields.length};${fields.map((field) => `${encoder.encode(field).length}:${field}`).join('')}`

const PRIMARY_GROUPS = new Map<string, number>([
  ['WingGeom', 0],
  ['Design', 1],
  ['XForm', 2],
  ['PropDesign', 2],
  ['Shape', 3],
])

function groupRank(group: string): number {
  const known = PRIMARY_GROUPS.get(group)
  if (known !== undefined) return known
  if (/^XSec_\d+$/i.test(group)) return 10 + Number(group.split('_')[1] || 0)
  if (/Airfoil|Blade/i.test(group)) return 40
  return 60
}

const parmListCache = new Map<string, InspectCacheEntry>()
const MAX_CACHE = 32

function cachePut(key: string, entry: InspectCacheEntry) {
  parmListCache.delete(key)
  parmListCache.set(key, entry)
  if (parmListCache.size > MAX_CACHE) {
    const oldest = parmListCache.keys().next().value
    if (oldest) parmListCache.delete(oldest)
  }
}

async function fetchGeomParmsBatched(
  geomId: string,
  query: string,
  isAlive: () => boolean,
): Promise<InspectCacheEntry> {
  // Single batched engine call: sections=1, parameters=1, dimensions=0, query=<filter>
  const payload = packet(['none', '', '', '1', '1', '0', query.trim(), '0', '0'])
  const reply = (await agentGeometryInspectV1(geomId, payload)) as {
    ok?: boolean
    missing?: string[]
    sections?: Array<{ id?: unknown; index?: unknown }>
    parameters?: Array<{
      id?: unknown
      name?: unknown
      group?: unknown
      groupName?: unknown
      container?: unknown
      value?: unknown
      active?: unknown
    }>
  }
  if (!isAlive() || !reply || reply.ok === false) {
    return { items: [], truncated: false }
  }

  const xsecIdxByContainerId = new Map<string, number>()
  for (const sec of reply.sections ?? []) {
    if (typeof sec.id === 'string' && typeof sec.index === 'number') {
      xsecIdxByContainerId.set(sec.id, sec.index)
    }
  }

  const out: NativeParmItem[] = []
  const seen = new Set<string>()
  for (const meta of reply.parameters ?? []) {
    if (!meta || meta.active === false) continue
    if (typeof meta.name !== 'string' || !meta.name) continue
    if (typeof meta.value !== 'number' || !Number.isFinite(meta.value)) continue
    const pid = typeof meta.id === 'string' ? meta.id : ''
    const rawGroup =
      typeof meta.group === 'string' && meta.group
        ? meta.group
        : typeof meta.groupName === 'string'
          ? meta.groupName
          : ''
    const secIdx =
      typeof meta.container === 'string' ? xsecIdxByContainerId.get(meta.container) : undefined
    const group =
      secIdx !== undefined && (rawGroup === 'XSec' || rawGroup === 'XSecCurve')
        ? `${rawGroup}_${secIdx}`
        : rawGroup
    const dedup = pid || `${group}::${meta.name}`
    if (seen.has(dedup)) continue
    seen.add(dedup)
    out.push({
      id: pid,
      name: meta.name,
      group,
      value: Number(meta.value.toPrecision(5)),
    })
  }

  // Never fabricate synthetic `${group}_${n}` names; show short native parm ID hint only on visual collision.
  const counts = new Map<string, number>()
  for (const item of out) {
    const k = `${item.group}::${item.name}`
    counts.set(k, (counts.get(k) ?? 0) + 1)
  }
  for (const item of out) {
    if ((counts.get(`${item.group}::${item.name}`) ?? 0) > 1 && item.id) {
      item.dupHint = item.id.slice(0, 6)
    }
  }

  out.sort(
    (a, b) =>
      groupRank(a.group) - groupRank(b.group) ||
      a.group.localeCompare(b.group) ||
      a.name.localeCompare(b.name),
  )
  const truncated = Array.isArray(reply.missing) && reply.missing.includes('parameter_results_truncated')
  return { items: out, truncated }
}

export function PinParamPicker() {
  const zh = useLocale((s) => s.locale === 'zh')
  const tree = useStore((s) => s.tree)
  const valuesRev = useStore((s) => s.valuesRev)
  const selectedId = useStore((s) => s.selectedId)
  const geomsById = useStore((s) => s.geomsById)
  const pinned = useRelayStore((s) => s.pinned)
  const togglePin = useRelayStore((s) => s.togglePin)

  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [debouncedQuery, setDebouncedQuery] = useState('')
  const [loading, setLoading] = useState(false)
  const [items, setItems] = useState<NativeParmItem[]>([])
  const [truncated, setTruncated] = useState(false)

  const targetGeomId = selectedId ?? tree?.active?.[0] ?? tree?.geoms?.[0]?.id ?? null
  const targetGeom = targetGeomId ? geomsById[targetGeomId] : null
  const pinCount = Object.keys(pinned).length
  const epochKey = tree?.modelEpoch ?? 'none'
  const baseKey = targetGeomId ? `${epochKey}:${targetGeomId}:${tree?.rev ?? 0}:${valuesRev}:` : ''

  useEffect(() => {
    setTruncated(false)
    setDebouncedQuery('')
  }, [targetGeomId, epochKey])

  // Debounce server-side query ONLY when initial unfiltered page was truncated
  useEffect(() => {
    const trimmed = query.trim().toLowerCase()
    if (!trimmed) {
      setDebouncedQuery('')
      return
    }
    const baseCached = baseKey ? parmListCache.get(baseKey) : undefined
    if (baseCached && !baseCached.truncated) {
      setDebouncedQuery('')
      return
    }
    const t = window.setTimeout(() => setDebouncedQuery(trimmed), 180)
    return () => window.clearTimeout(t)
  }, [query, baseKey])

  const effectiveQuery = truncated ? debouncedQuery : ''
  const cacheKey = targetGeomId ? `${baseKey}${effectiveQuery}` : ''

  useEffect(() => {
    if (!open || !targetGeomId) return
    const cached = parmListCache.get(cacheKey)
    if (cached) {
      setItems(cached.items)
      setTruncated((prev) => (effectiveQuery === '' ? cached.truncated : prev))
      setLoading(false)
      return
    }
    let active = true
    setLoading(true)
    void fetchGeomParmsBatched(targetGeomId, effectiveQuery, () => active)
      .then((next) => {
        if (!active) return
        cachePut(cacheKey, next)
        setItems(next.items)
        if (effectiveQuery === '') setTruncated(next.truncated)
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
  }, [open, targetGeomId, cacheKey, effectiveQuery])

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase()
    if (!q) return items
    return items.filter((it) => {
      const qualified = it.group ? `${it.group}.${it.name}`.toLowerCase() : it.name.toLowerCase()
      return it.name.toLowerCase().includes(q) || it.group.toLowerCase().includes(q) || qualified.includes(q)
    })
  }, [items, query])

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
      <div className="pin-picker" data-testid="pin-param-picker-popover">
        <div className="pin-picker-head">
          <span>
            {targetGeom
              ? `${targetGeom.name} (${geomTypeLabel(targetGeom.type, zh)})`
              : zh
                ? '锁定参数'
                : 'Pin Parameter'}
          </span>
          {!loading && items.length > 0 && (
            <span style={{ fontSize: 10, color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
              {filtered.length}/{items.length}{truncated ? '+' : ''}
            </span>
          )}
        </div>
        <input
          className="pin-picker-input"
          data-testid="pin-param-search"
          autoFocus
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={zh ? '搜索任意参数或分组 (如 XSec_2.Sweep)…' : 'Filter any parm or group (e.g. XSec_2.Sweep)…'}
        />
        <div className="pin-picker-list">
          {loading ? (
            <div className="outliner-empty">{zh ? '发现全部原生参数…' : 'Discovering all native parameters…'}</div>
          ) : filtered.length === 0 ? (
            <div className="outliner-empty">{zh ? '无匹配参数' : 'No matching parameters'}</div>
          ) : (
            filtered.slice(0, 120).map((item) => {
              const key = pinKey(targetGeomId!, item.name, item.group)
              const isPinned = Boolean(pinned[key])
              return (
                <button
                  key={item.id || `${item.group}::${item.name}`}
                  type="button"
                  data-parm-group={item.group}
                  data-parm-name={item.name}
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
                  <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5, minWidth: 0, overflow: 'hidden' }}>
                    {isPinned && <span>🔒</span>}
                    {item.group && (
                      <span
                        style={{
                          fontSize: 9.5,
                          padding: '0 4px',
                          borderRadius: 3,
                          background: 'var(--bg-surface-hover)',
                          color: 'var(--text-muted)',
                          fontFamily: 'var(--font-mono)',
                          flexShrink: 0,
                        }}
                      >
                        {item.group}
                      </span>
                    )}
                    <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {item.name}
                      {item.dupHint ? ` (${item.dupHint})` : ''}
                    </span>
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
