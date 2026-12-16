/**
 * Domain Relay Store:
 * - Non-destructive peekManualEditDiff() for live RelayBar preview (NEVER advances baseline!)
 * - Explicit commitManualEditBaseline() only on confirmed send or genuine model load
 * - Snapshot / Restore baseline hooks for lossless candidate Apply/Undo
 * - Fair multi-geometry round-robin truncation so primary wing params never starve tail edits
 * - Cross-turn PinnedParms store bound to live modelEpoch
 */
import { create } from 'zustand'
import { useStore } from '../../store'
import { agentGeometryInspectV1, callGuarded } from '../../api/wasmEngine'
import type { PinnedParm } from '../../kernel/transport/contractAdapter'
import { encodePacket, utf8ByteLength } from '../../lib/packet'

export interface ManualGeomChange {
  id: string
  name: string
  type: string
}

export interface ManualParmChange {
  geom_id: string
  geom_name: string
  group: string
  parm: string
  parm_id?: string
  old: number
  val: number
}

export interface ManualEditDiff {
  from_rev: number
  to_rev: number
  added_geoms?: ManualGeomChange[]
  removed_geoms?: ManualGeomChange[]
  changed_parms?: ManualParmChange[]
  other_geoms?: string[]
  truncated?: number
}

export interface ManualBaselineSnapshot {
  epoch: string
  rev: number
  valuesRev: number
  geoms: Record<string, { name: string; type: string }>
  parms: Record<string, { name: string; value: number }>
  pinned: Record<string, PinnedParm>
}

const MAX_MANUAL_DIFF_BYTES = 496

// Keep whole-geometry dimensions ahead of cascaded section changes in the compact relay.
const OVERALL_PARM_NAMES = new Set(['TotalArea', 'TotalChord', 'TotalAR', 'Length', 'Diameter'])
const PRIMARY_PARM_NAMES = new Set([
  'Span', 'Root_Chord', 'Tip_Chord', 'Sweep', 'Dihedral', 'Twist',
  'ThickChord', 'Camber', 'X_Rel_Location', 'Y_Rel_Location', 'Z_Rel_Location',
  'X_Rel_Rotation', 'Y_Rel_Rotation', 'Z_Rel_Rotation', 'Scale', 'Mass', 'Density',
])
const DERIVED_PARM_RE = /^(Projected|TotalProjected|OutTE|InTE|SecSweep|Avg_|Aspect$|Area$|BBox_)/

function parmPriority(name: string): number {
  if (name === 'TotalSpan') return -2
  if (OVERALL_PARM_NAMES.has(name)) return -1
  if (PRIMARY_PARM_NAMES.has(name)) return 0
  return DERIVED_PARM_RE.test(name) ? 2 : 1
}

const roundCompact = (n: number) => (Math.abs(n) < 1e-12 ? 0 : Number(n.toPrecision(6)))
const boundText = (value: string, max: number) => Array.from(value).slice(0, max).join('')

let baseline: ManualBaselineSnapshot | null = null
let baselineSeq = 0
let previewSeq = 0

function collectGeoms(geomsById: Record<string, { name: string; type: string }>) {
  const out: Record<string, { name: string; type: string }> = {}
  for (const [id, g] of Object.entries(geomsById)) {
    out[id] = { name: boundText(g.name, 40), type: boundText(g.type, 24) }
  }
  return out
}

async function readParmSnapshot(epoch: string): Promise<Record<string, { name: string; value: number }> | null> {
  try {
    const raw = await callGuarded<Record<string, { name?: unknown; value?: unknown }>>('agentParmSnapshot', '', '', 0, epoch)
    if (!raw || typeof raw !== 'object') return null
    const out: Record<string, { name: string; value: number }> = {}
    for (const [id, entry] of Object.entries(raw)) {
      if (entry && typeof entry.name === 'string' && typeof entry.value === 'number' && Number.isFinite(entry.value)) {
        out[id] = { name: entry.name, value: entry.value }
      }
    }
    return out
  } catch {
    return null
  }
}

async function resolveParmOwners(
  epoch: string,
  geoms: Record<string, { name: string; type: string }>,
  changedIds: Set<string>,
  changedNames: string[],
) {
  const owners = new Map<string, { geom_id: string; geom_name: string; group: string }>()
  if (!changedIds.size || !changedNames.length) return owners
  const uniqueNames = [...new Set(changedNames)].slice(0, 64)
  const payload = encodePacket(['none', '', '', '0', '1', '0', '', String(uniqueNames.length), ...uniqueNames, '0'])
  const allGeomIds = Object.keys(geoms)
  // Resolve across all geoms in bounded batches of 32 so complex 50+ part models never lose ownership.
  for (let i = 0; i < allGeomIds.length && owners.size < changedIds.size; i += 32) {
    const batch = allGeomIds.slice(i, i + 32)
    await Promise.all(
      batch.map(async (geomId) => {
        try {
          const reply = (await agentGeometryInspectV1(geomId, payload)) as {
            ok?: boolean
            modelEpoch?: string
            parameters?: Array<{ id?: unknown; group?: unknown }>
          }
          if (!reply || reply.ok === false || (reply.modelEpoch && reply.modelEpoch !== epoch)) return
          const meta = geoms[geomId]
          for (const p of reply.parameters ?? []) {
            if (typeof p.id === 'string' && changedIds.has(p.id) && !owners.has(p.id)) {
              owners.set(p.id, {
                geom_id: geomId,
                geom_name: meta?.name ?? geomId,
                group: typeof p.group === 'string' ? boundText(p.group, 32) : '',
              })
            }
          }
        } catch {
          /* best-effort owner resolution */
        }
      }),
    )
  }
  return owners
}

/** Fair multi-geometry round-robin selection so wing edits never starve tail/fuselage edits. */
function fairSelectParms(all: ManualParmChange[], maxItems = 12): { kept: ManualParmChange[]; overflowGeoms: string[] } {
  const byGeom = new Map<string, ManualParmChange[]>()
  const seenGeomParm = new Set<string>()
  for (const item of all) {
    // Disambiguate identically named section parms by (geom_id, group, parm) so XSec_1.Sweep
    // and XSec_2.Sweep remain distinct without colliding in UI chips.
    const dedupKey = `${item.geom_id || '__unknown__'}::${item.group}::${item.parm}`
    if (seenGeomParm.has(dedupKey)) continue
    seenGeomParm.add(dedupKey)
    const key = item.geom_id || '__unknown__'
    const bucket = byGeom.get(key) ?? []
    bucket.push(item)
    byGeom.set(key, bucket)
  }
  for (const bucket of byGeom.values()) {
    bucket.sort((a, b) => parmPriority(a.parm) - parmPriority(b.parm) || a.parm.localeCompare(b.parm))
  }
  const kept: ManualParmChange[] = []
  const queues = [...byGeom.values()]
  while (kept.length < maxItems && queues.some((q) => q.length > 0)) {
    for (const q of queues) {
      if (kept.length >= maxItems) break
      const next = q.shift()
      if (next) kept.push(next)
    }
  }
  const overflowGeoms = [...new Set(
    queues.flat().map((item) => item.geom_name).filter((n) => n && !kept.some((k) => k.geom_name === n)),
  )]
  return { kept, overflowGeoms }
}

function wireByteLength(diff: ManualEditDiff): number {
  const wire: Record<string, unknown> = {
    from_rev: diff.from_rev,
    to_rev: diff.to_rev,
  }
  if (diff.added_geoms?.length) wire.added_geoms = diff.added_geoms
  if (diff.removed_geoms?.length) wire.removed_geoms = diff.removed_geoms
  if (diff.changed_parms?.length) {
    wire.changed_parms = diff.changed_parms.map(({ geom_id, geom_name, group, parm, old, val }) => ({
      geom_id,
      geom_name,
      group,
      parm,
      old,
      val,
    }))
  }
  if (typeof diff.truncated === 'number' && diff.truncated >= 1) wire.truncated = diff.truncated
  return utf8ByteLength(JSON.stringify(wire))
}

function fitBudget(diff: ManualEditDiff): ManualEditDiff {
  const fits = (c: ManualEditDiff) => wireByteLength(c) <= MAX_MANUAL_DIFF_BYTES
  if (fits(diff)) return diff
  const next: ManualEditDiff = { ...diff }
  let dropped = next.truncated ?? 0
  while (next.changed_parms && next.changed_parms.length > 1 && !fits(next)) {
    next.changed_parms = next.changed_parms.slice(0, -1)
    dropped++
    next.truncated = dropped
  }
  while (next.added_geoms && next.added_geoms.length > 1 && !fits(next)) {
    next.added_geoms = next.added_geoms.slice(0, -1)
    dropped++
    next.truncated = dropped
  }
  while (next.removed_geoms && next.removed_geoms.length > 1 && !fits(next)) {
    next.removed_geoms = next.removed_geoms.slice(0, -1)
    dropped++
    next.truncated = dropped
  }
  if (!fits(next) && next.changed_parms?.length) {
    dropped += next.changed_parms.length
    delete next.changed_parms
    next.truncated = dropped
  }
  if (!fits(next) && next.added_geoms?.length) {
    dropped += next.added_geoms.length
    delete next.added_geoms
    next.truncated = dropped
  }
  if (!fits(next) && next.removed_geoms?.length) {
    dropped += next.removed_geoms.length
    delete next.removed_geoms
    next.truncated = dropped
  }
  if (!fits(next) && next.other_geoms?.length) delete next.other_geoms
  return next
}

async function computeManualDiff(advanceBaseline: boolean): Promise<ManualEditDiff | undefined> {
  const { tree, geomsById, valuesRev } = useStore.getState()
  if (!tree || !tree.modelEpoch || tree.modelEpochValid === false) return undefined
  const epoch = tree.modelEpoch

  if (!baseline || baseline.epoch !== epoch) {
    await syncManualBaseline()
    return undefined
  }
  if (baseline.rev === tree.rev && baseline.valuesRev === valuesRev) {
    return undefined
  }

  const prev = baseline
  const currGeoms = collectGeoms(geomsById)
  const currParms = await readParmSnapshot(epoch)
  if (!currParms) return undefined

  const added: ManualGeomChange[] = []
  const removed: ManualGeomChange[] = []
  for (const [id, meta] of Object.entries(currGeoms)) if (!prev.geoms[id]) added.push({ id, ...meta })
  for (const [id, meta] of Object.entries(prev.geoms)) if (!currGeoms[id]) removed.push({ id, ...meta })

  const rawChanges: Array<{ id: string; name: string; old: number; val: number }> = []
  for (const [id, cur] of Object.entries(currParms)) {
    // Docking a parameter panel resizes the viewport without editing the aircraft.
    if (cur.name === 'ViewportX' || cur.name === 'ViewportY') continue
    const oldEntry = prev.parms[id]
    if (!oldEntry) continue
    const tol = 1e-6 * Math.max(1, Math.abs(oldEntry.value), Math.abs(cur.value))
    if (Math.abs(cur.value - oldEntry.value) > tol) {
      rawChanges.push({ id, name: cur.name, old: roundCompact(oldEntry.value), val: roundCompact(cur.value) })
    }
  }

  if (advanceBaseline) {
    baseline = {
      epoch,
      rev: tree.rev,
      valuesRev,
      geoms: currGeoms,
      parms: currParms,
      pinned: { ...useRelayStore.getState().pinned },
    }
  }

  if (!added.length && !removed.length && !rawChanges.length) {
    return undefined
  }

  rawChanges.sort((a, b) => parmPriority(a.name) - parmPriority(b.name) || a.name.localeCompare(b.name))
  const candidates = rawChanges.slice(0, 64)
  const owners = await resolveParmOwners(
    epoch,
    currGeoms,
    new Set(candidates.map((c) => c.id)),
    candidates.map((c) => c.name),
  )

  const resolved: ManualParmChange[] = candidates.map((c) => {
    const owner = owners.get(c.id)
    return {
      geom_id: owner?.geom_id ?? '',
      geom_name: owner?.geom_name ?? '',
      group: owner?.group ?? '',
      parm: boundText(c.name, 40),
      parm_id: c.id,
      old: c.old,
      val: c.val,
    }
  })

  const { kept, overflowGeoms } = fairSelectParms(resolved, 12)
  const diff: ManualEditDiff = {
    from_rev: prev.rev,
    to_rev: tree.rev,
    ...(added.length ? { added_geoms: added.slice(0, 6) } : {}),
    ...(removed.length ? { removed_geoms: removed.slice(0, 6) } : {}),
    ...(kept.length ? { changed_parms: kept } : {}),
    ...(overflowGeoms.length ? { other_geoms: overflowGeoms.slice(0, 8) } : {}),
    ...(rawChanges.length > kept.length ? { truncated: rawChanges.length - kept.length } : {}),
  }
  return fitBudget(diff)
}

export async function syncManualBaseline(): Promise<void> {
  const seq = ++baselineSeq
  ++previewSeq
  const { tree } = useStore.getState()
  if (!tree || !tree.modelEpoch || tree.modelEpochValid === false) {
    baseline = null
    useRelayStore.setState({ previewDiff: null })
    return
  }
  useRelayStore.setState({ previewDiff: null })
  const parms = await readParmSnapshot(tree.modelEpoch)
  if (!parms || seq !== baselineSeq) return
  const current = useStore.getState()
  if (!current.tree || current.tree.modelEpoch !== tree.modelEpoch) return
  baseline = {
    epoch: current.tree.modelEpoch,
    rev: current.tree.rev,
    valuesRev: current.valuesRev,
    geoms: collectGeoms(current.geomsById),
    parms,
    pinned: { ...useRelayStore.getState().pinned },
  }
  useRelayStore.setState({
    previewDiff: null,
    baselineRev: current.tree.rev,
    baselineEpoch: current.tree.modelEpoch,
  })
}

export function snapshotManualBaseline(): ManualBaselineSnapshot | null {
  const pinnedCopy = { ...useRelayStore.getState().pinned }
  if (!baseline) {
    const { tree, geomsById, valuesRev } = useStore.getState()
    if (!Object.keys(pinnedCopy).length || !tree?.modelEpoch) return null
    return {
      epoch: tree.modelEpoch,
      rev: tree.rev,
      valuesRev,
      geoms: collectGeoms(geomsById),
      parms: {},
      pinned: pinnedCopy,
    }
  }
  return {
    epoch: baseline.epoch,
    rev: baseline.rev,
    valuesRev: baseline.valuesRev,
    geoms: { ...baseline.geoms },
    parms: { ...baseline.parms },
    pinned: pinnedCopy,
  }
}

/** Rebind pinned locks to the post-apply epoch so reconcileEpoch does not wipe them. */
export function rebindPinnedEpoch(nextEpoch: string): void {
  useRelayStore.setState((s) =>
    Object.keys(s.pinned).length ? { pinnedEpoch: nextEpoch } : s,
  )
}

export function restoreManualBaseline(snap: ManualBaselineSnapshot | null, nextEpoch?: string): void {
  ++baselineSeq
  ++previewSeq
  const targetEpoch = nextEpoch ?? snap?.epoch ?? null
  baseline = snap
    ? {
        epoch: targetEpoch ?? snap.epoch,
        rev: snap.rev,
        valuesRev: snap.valuesRev,
        geoms: { ...snap.geoms },
        parms: { ...snap.parms },
        pinned: { ...snap.pinned },
      }
    : null
  const restoredPinned = snap ? { ...snap.pinned } : {}
  useRelayStore.setState({
    baselineRev: snap?.rev ?? null,
    baselineEpoch: targetEpoch,
    pinned: restoredPinned,
    pinnedEpoch: Object.keys(restoredPinned).length ? targetEpoch : null,
  })
}

export function clearManualBaseline(): void {
  ++baselineSeq
  ++previewSeq
  baseline = null
  useRelayStore.setState({ previewDiff: null, baselineRev: null, baselineEpoch: null })
}

/** Non-destructive preview for RelayBar (NEVER advances baseline!). */
export async function peekManualEditDiff(): Promise<ManualEditDiff | undefined> {
  return computeManualDiff(false)
}

/** Consuming capture called ONLY when a user turn is sent to Agent. */
export async function commitManualEditDiff(): Promise<ManualEditDiff | undefined> {
  const seq = ++baselineSeq
  ++previewSeq
  const diff = await computeManualDiff(true)
  if (seq === baselineSeq) {
    useRelayStore.setState({
      previewDiff: null,
      baselineRev: baseline?.rev ?? null,
      baselineEpoch: baseline?.epoch ?? null,
    })
  }
  return diff
}

export const pinKey = (geomId: string, parm: string, group?: string) =>
  group ? `${geomId}::${group}::${parm}` : `${geomId}::${parm}`

interface RelayState {
  baselineEpoch: string | null
  baselineRev: number | null
  previewDiff: ManualEditDiff | null
  pinnedEpoch: string | null
  pinned: Record<string, PinnedParm>
  refreshPreview: () => Promise<void>
  togglePin: (parm: PinnedParm) => void
  removePin: (key: string) => void
  clearPins: () => void
  applyApprovedPinnedConflicts: (conflicts: unknown[]) => void
  reconcileEpoch: (epoch: string | null) => void
}

export const useRelayStore = create<RelayState>((set, get) => ({
  baselineEpoch: null,
  baselineRev: null,
  previewDiff: null,
  pinnedEpoch: null,
  pinned: {},

  refreshPreview: async () => {
    const pSeq = ++previewSeq
    const bSeq = baselineSeq
    const diff = await peekManualEditDiff()
    if (pSeq === previewSeq && bSeq === baselineSeq) set({ previewDiff: diff ?? null })
  },

  togglePin: (parm) => {
    const epoch = useStore.getState().tree?.modelEpoch ?? null
    const key = pinKey(parm.geom_id, parm.parm, parm.group)
    set((s) => {
      const next = { ...s.pinned }
      if (next[key]) delete next[key]
      else next[key] = parm
      return { pinned: next, pinnedEpoch: epoch }
    })
  },

  removePin: (key) =>
    set((s) => {
      const next = { ...s.pinned }
      delete next[key]
      return { pinned: next }
    }),

  clearPins: () => set({ pinned: {}, pinnedEpoch: null }),

  applyApprovedPinnedConflicts: (conflicts) => {
    if (!Array.isArray(conflicts) || conflicts.length === 0) return
    set((s) => {
      const next = { ...s.pinned }
      let changed = false
      for (const raw of conflicts) {
        if (!raw || typeof raw !== 'object') continue
        const c = raw as Record<string, unknown>
        const geomId = typeof c.geom_id === 'string' ? c.geom_id : ''
        const parm = typeof c.parm === 'string' ? c.parm : ''
        const group = typeof c.group === 'string' ? c.group : ''
        const exactKey = pinKey(geomId, parm, group)
        let matchedKey = exactKey in next ? exactKey : ''
        if (!matchedKey && geomId && parm) {
          matchedKey =
            Object.keys(next).find((k) => {
              const entry = next[k]
              return entry.geom_id === geomId && entry.parm === parm && (!group || entry.group === group)
            }) ?? ''
        }
        if (!matchedKey) continue
        const proposed = c.proposed_value
        if (proposed === 'DELETED_OR_REPLACED') {
          delete next[matchedKey]
          changed = true
        } else if (typeof proposed === 'number' && Number.isFinite(proposed)) {
          const existing = next[matchedKey]
          const nextGeomId =
            typeof c.matched_geom_id === 'string' && c.matched_geom_id ? c.matched_geom_id : existing.geom_id
          const nextParmId =
            typeof c.matched_parm_id === 'string' && c.matched_parm_id ? c.matched_parm_id : existing.parm_id
          const updated: PinnedParm = {
            ...existing,
            geom_id: nextGeomId,
            ...(nextParmId ? { parm_id: nextParmId } : {}),
            value: proposed,
          }
          const nextKey = pinKey(updated.geom_id, updated.parm, updated.group)
          if (nextKey !== matchedKey) delete next[matchedKey]
          next[nextKey] = updated
          changed = true
        }
      }
      return changed ? { pinned: next } : s
    })
  },

  reconcileEpoch: (epoch) => {
    if (!epoch) return
    const cur = get().pinnedEpoch
    if (cur && cur !== epoch) {
      set({ pinned: {}, pinnedEpoch: epoch })
    }
    if (!baseline || baseline.epoch !== epoch) {
      void syncManualBaseline()
    }
  },
}))

// Expose maintained E2E interoperability hook on window (used by e2e-modeling-interop.mjs)
if (typeof window !== 'undefined') {
  window.__webvspManualEditDiff = {
    syncBaseline: syncManualBaseline,
    captureDiff: commitManualEditDiff,
    peekDiff: peekManualEditDiff,
    clearBaseline: clearManualBaseline,
  }
}
