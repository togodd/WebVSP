/**
 * Dynamic Full-Parameter PinParamPicker (E3):
 * - Discovers 100% of linkable native OpenVSP parameters for the selected geometry
 *   via `api.geomParmIds(geomId)` + chunked `api.geomParm(geomId, pid)` (no 16-parm whitelist!).
 * - Disambiguates multi-section parameters by `(group, name)` (e.g. `XSec_1.Sweep` vs `XSec_2.Sweep`).
 * - Supports instant search across group, parameter name, or `group.name`.
 */
import { useEffect, useMemo, useState } from 'react'
import { api } from '../../api/client'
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

const parmListCache = new Map<string, NativeParmItem[]>()
const MAX_CACHE = 16

function cachePut(key: string, items: NativeParmItem[]) {
  parmListCache.delete(key)
  parmListCache.set(key, items)
  if (parmListCache.size > MAX_CACHE) {
    const oldest = parmListCache.keys().next().value
    if (oldest) parmListCache.delete(oldest)
  }
}

async function fetchAllGeomParms(geomId: string, isAlive: () => boolean): Promise<NativeParmItem[]> {
  const [ids, surfs] = await Promise.all([
    api.geomParmIds(geomId),
    api.geomXSecs(geomId).catch(() => []),
  ])
  if (!isAlive() || !Array.isArray(ids) || ids.length === 0) return []

  // Map every XSec parm ID (and XSec container ID) to its exact OpenVSP section index (XSec_0, XSec_1, XSec_2...)
  const xsecIdxByParmId = new Map<string, number>()
  const xsecIdxByContainerId = new Map<string, number>()
  const xsecList: Array<{ id: string; idx: number }> = []
  for (const surf of surfs) {
    for (let i = 0; i < (surf.xsecs?.length ?? 0) && xsecList.length < 32; i++) {
      const xid = surf.xsecs[i]
      if (!xid) continue
      xsecIdxByContainerId.set(xid, i)
      xsecList.push({ id: xid, idx: i })
    }
  }
  if (xsecList.length > 0) {
    const xsecParmLists = await Promise.all(
      xsecList.map((entry) =>
        api
          .xsecParmIds(entry.id)
          .then((pids) => ({ idx: entry.idx, pids }))
          .catch(() => ({ idx: entry.idx, pids: [] as string[] })),
      ),
    )
    if (!isAlive()) return []
    for (const { idx, pids } of xsecParmLists) {
      for (const pid of pids) {
        if (!xsecIdxByParmId.has(pid)) xsecIdxByParmId.set(pid, idx)
      }
    }
  }

  const out: NativeParmItem[] = []
  const seen = new Set<string>()
  const CHUNK = 28
  for (let i = 0; i < ids.length; i += CHUNK) {
    if (!isAlive()) return []
    const slice = ids.slice(i, i + CHUNK)
    const metas = await Promise.all(
      slice.map((pid) =>
        api
          .geomParm(geomId, pid)
          .then((m) => ({ pid, meta: m }))
          .catch(() => null),
      ),
    )
    for (const entry of metas) {
      if (!entry?.meta) continue
      const { pid, meta } = entry
      if (meta.active === false) continue
      if (typeof meta.name !== 'string' || !meta.name) continue
      if (typeof meta.value !== 'number' || !Number.isFinite(meta.value)) continue
      const rawGroup = typeof meta.group === 'string' && meta.group ? meta.group : (meta.groupName ?? '')
      const secIdx =
        xsecIdxByParmId.get(pid) ??
        (typeof meta.container === 'string' ? xsecIdxByContainerId.get(meta.container) : undefined)
      let group = rawGroup
      if (secIdx !== undefined && (rawGroup === 'XSec' || rawGroup === 'XSecCurve')) {
        group = `${rawGroup}_${secIdx}`
      }
      const dedup = pid || `${group}::${meta.name}`
      if (seen.has(dedup)) continue
      seen.add(dedup)
      out.push({
        id: typeof meta.id === 'string' && meta.id ? meta.id : pid,
        name: meta.name,
        group,
        value: Number(meta.value.toPrecision(5)),
      })
    }
  }

  // Final collision guard: if any distinct parm IDs still share (group, name), suffix group deterministically
  const counts = new Map<string, number>()
  for (const item of out) {
    const k = `${item.group}::${item.name}`
    counts.set(k, (counts.get(k) ?? 0) + 1)
  }
  const seenDup = new Map<string, number>()
  for (const item of out) {
    const k = `${item.group}::${item.name}`
    if ((counts.get(k) ?? 0) > 1) {
      const n = (seenDup.get(k) ?? 0) + 1
      seenDup.set(k, n)
      item.group = item.group ? `${item.group}_${n}` : `Group_${n}`
    }
  }

  out.sort((a, b) => groupRank(a.group) - groupRank(b.group) || a.group.localeCompare(b.group) || a.name.localeCompare(b.name))
  return out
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
  const [loading, setLoading] = useState(false)
  const [items, setItems] = useState<NativeParmItem[]>([])

  const targetGeomId = selectedId ?? tree?.active?.[0] ?? tree?.geoms?.[0]?.id ?? null
  const targetGeom = targetGeomId ? geomsById[targetGeomId] : null
  const pinCount = Object.keys(pinned).length
  const cacheKey = targetGeomId ? `${targetGeomId}:${tree?.rev ?? 0}:${valuesRev}` : ''

  useEffect(() => {
    if (!open || !targetGeomId) return
    const cached = parmListCache.get(cacheKey)
    if (cached) {
      setItems(cached)
      setLoading(false)
      return
    }
    let active = true
    setLoading(true)
    void fetchAllGeomParms(targetGeomId, () => active)
      .then((next) => {
        if (!active) return
        cachePut(cacheKey, next)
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
  }, [open, targetGeomId, cacheKey])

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
              {filtered.length}/{items.length}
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
