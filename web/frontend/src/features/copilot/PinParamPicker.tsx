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
import { geomTypeLabel, useLocale, useT } from '../../i18n'
import { encodePacket } from '../../lib/packet'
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

const EMPTY_PARM_ITEMS: NativeParmItem[] = []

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
  const payload = encodePacket(['none', '', '', '1', '1', '0', query.trim(), '0', '0'])
  const reply = (await agentGeometryInspectV1(geomId, payload)) as {
    ok?: boolean
    missing?: string[]
    sections?: Array<{ id?: unknown; index?: unknown; xsecs?: unknown[] }>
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
  for (const surf of reply.sections ?? []) {
    if (Array.isArray(surf.xsecs)) {
      surf.xsecs.forEach((xid, idx) => {
        if (typeof xid === 'string' && xid) {
          xsecIdxByContainerId.set(xid, idx)
        }
      })
    } else if (typeof surf.id === 'string' && typeof surf.index === 'number') {
      xsecIdxByContainerId.set(surf.id, surf.index)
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
  const locale = useLocale((s) => s.locale)
  const t = useT()
  const tree = useStore((s) => s.tree)
  const valuesRev = useStore((s) => s.valuesRev)
  const selectedId = useStore((s) => s.selectedId)
  const geomsById = useStore((s) => s.geomsById)
  const pinned = useRelayStore((s) => s.pinned)
  const togglePin = useRelayStore((s) => s.togglePin)

  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [debouncedState, setDebouncedState] = useState<{ scope: string; value: string }>({
    scope: '',
    value: '',
  })
  const [fetched, setFetched] = useState<{ key: string; entry: InspectCacheEntry } | null>(null)

  const targetGeomId = selectedId ?? tree?.active?.[0] ?? tree?.geoms?.[0]?.id ?? null
  const targetGeom = targetGeomId ? geomsById[targetGeomId] : null
  const pinCount = Object.keys(pinned).length
  const epochKey = tree?.modelEpoch ?? 'none'
  const geomScope = `${epochKey}:${targetGeomId ?? ''}`
  const baseKey = targetGeomId ? `${epochKey}:${targetGeomId}:${tree?.rev ?? 0}:${valuesRev}:` : ''
  const baseCached = baseKey ? parmListCache.get(baseKey) : undefined
  const baseEntry = baseCached ?? (baseKey && fetched?.key === baseKey ? fetched.entry : undefined)
  const truncated = baseEntry?.truncated ?? false

  const trimmedQuery = query.trim().toLowerCase()
  const needsServerQuery = Boolean(trimmedQuery && !(baseCached && !baseCached.truncated))
  const debouncedQuery =
    needsServerQuery && debouncedState.scope === geomScope ? debouncedState.value : ''

  // Debounce server-side query ONLY when initial unfiltered page was truncated
  useEffect(() => {
    if (!needsServerQuery) return
    const timer = window.setTimeout(
      () => setDebouncedState({ scope: geomScope, value: trimmedQuery }),
      180,
    )
    return () => window.clearTimeout(timer)
  }, [needsServerQuery, geomScope, trimmedQuery])

  const effectiveQuery = truncated ? debouncedQuery : ''
  const cacheKey = targetGeomId ? `${baseKey}${effectiveQuery}` : ''
  const cachedEntry = cacheKey ? parmListCache.get(cacheKey) : undefined
  const activeEntry = cachedEntry ?? (cacheKey && fetched?.key === cacheKey ? fetched.entry : undefined)
  const items = activeEntry?.items ?? EMPTY_PARM_ITEMS
  const loading = open && Boolean(targetGeomId) && !activeEntry

  useEffect(() => {
    if (!open || !targetGeomId || cachedEntry) return
    let active = true
    void fetchGeomParmsBatched(targetGeomId, effectiveQuery, () => active)
      .then((next) => {
        if (!active) return
        cachePut(cacheKey, next)
        setFetched({ key: cacheKey, entry: next })
      })
      .catch(() => {
        if (active) setFetched({ key: cacheKey, entry: { items: [], truncated: false } })
      })
    return () => {
      active = false
    }
  }, [open, targetGeomId, cacheKey, effectiveQuery, cachedEntry])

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
              ? t('pin.pickerTitleGeom', { name: targetGeom.name })
              : t('pin.selectComponentFirst')
          }
          aria-label={t('pin.pinParamAria')}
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
              ? `${targetGeom.name} (${geomTypeLabel(targetGeom.type, locale)})`
              : t('pin.pinParamHeading')}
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
          placeholder={t('pin.searchPlaceholder')}
        />
        <div className="pin-picker-list">
          {loading ? (
            <div className="outliner-empty">{t('pin.discovering')}</div>
          ) : filtered.length === 0 ? (
            <div className="outliner-empty">{t('pin.noMatches')}</div>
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
