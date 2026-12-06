/** Automatic delta sensing for manual FLTK / 3D viewport edits (< 500 B compact diff). */
import { useStore } from '../../store'
import { agentGeometryInspectV1, callGuarded } from '../../api/wasmEngine'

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
  old: number
  val: number
}

export interface ManualEditDiff {
  from_rev: number
  to_rev: number
  added_geoms?: ManualGeomChange[]
  removed_geoms?: ManualGeomChange[]
  changed_parms?: ManualParmChange[]
  truncated?: number
}

type RawParmEntry = { name?: unknown; value?: unknown }
type RawParmSnapshot = Record<string, RawParmEntry>
type GeomMeta = { name: string; type: string }

interface ParmBaseline {
  epoch: string
  rev: number
  valuesRev: number
  geoms: Record<string, GeomMeta>
  parms: Record<string, { name: string; value: number }>
}

const MAX_MANUAL_DIFF_BYTES = 490
const encoder = new TextEncoder()
const packet = (fields: string[]) =>
  `${fields.length};${fields.map(field => `${encoder.encode(field).length}:${field}`).join('')}`

let baseline: ParmBaseline | null = null
let lastCapturedDiff: ManualEditDiff | null = null

const roundCompact = (n: number): number =>
  Math.abs(n) < 1e-12 ? 0 : Number(n.toPrecision(6))

const boundText = (value: string, max: number): string =>
  Array.from(value).slice(0, max).join('')

function collectGeoms(geomsById: Record<string, { name: string; type: string }>): Record<string, GeomMeta> {
  const out: Record<string, GeomMeta> = {}
  for (const [id, g] of Object.entries(geomsById)) {
    out[id] = { name: boundText(g.name, 40), type: boundText(g.type, 24) }
  }
  return out
}

async function readParmSnapshot(epoch: string): Promise<Record<string, { name: string; value: number }> | null> {
  try {
    const raw = await callGuarded<RawParmSnapshot>('agentParmSnapshot', '', '', 0, epoch)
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
  geoms: Record<string, GeomMeta>,
  changedIds: Set<string>,
  changedNames: string[],
): Promise<Map<string, { geom_id: string; geom_name: string; group: string }>> {
  const owners = new Map<string, { geom_id: string; geom_name: string; group: string }>()
  if (!changedIds.size || !changedNames.length) return owners
  const uniqueNames = [...new Set(changedNames)].slice(0, 16)
  const payload = packet(['none', '', '', '0', '1', '0', '', String(uniqueNames.length), ...uniqueNames, '0'])
  const geomIds = Object.keys(geoms).slice(0, 24)
  await Promise.all(
    geomIds.map(async geomId => {
      try {
        const reply = await agentGeometryInspectV1(geomId, payload) as {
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
  return owners
}

function fitBudget(diff: ManualEditDiff): ManualEditDiff {
  const fits = (candidate: ManualEditDiff) =>
    encoder.encode(JSON.stringify(candidate)).length <= MAX_MANUAL_DIFF_BYTES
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
  if (!fits(next)) {
    if (next.changed_parms?.length) {
      dropped += next.changed_parms.length
      delete next.changed_parms
      next.truncated = dropped
    }
  }
  return next
}

const PRIMARY_PARM_NAMES = new Set([
  'TotalSpan', 'TotalArea', 'TotalChord', 'TotalAR', 'Length', 'Diameter',
  'Span', 'Root_Chord', 'Tip_Chord', 'Sweep', 'Dihedral', 'Twist',
  'ThickChord', 'Camber', 'X_Rel_Location', 'Y_Rel_Location', 'Z_Rel_Location',
  'X_Rel_Rotation', 'Y_Rel_Rotation', 'Z_Rel_Rotation', 'Scale', 'Mass', 'Density',
])

const DERIVED_PARM_RE = /^(Projected|TotalProjected|OutTE|InTE|SecSweep|Avg_|Aspect$|Area$|BBox_)/

function parmPriority(name: string): number {
  if (PRIMARY_PARM_NAMES.has(name)) return 0
  if (DERIVED_PARM_RE.test(name)) return 2
  return 1
}

/** Capture current live model parameters as the clean baseline for future manual edits. */
export async function syncManualEditBaseline(): Promise<void> {
  const { tree, geomsById, valuesRev } = useStore.getState()
  if (!tree || !tree.modelEpoch || tree.modelEpochValid === false) {
    baseline = null
    return
  }
  const parms = await readParmSnapshot(tree.modelEpoch)
  if (!parms) return
  const current = useStore.getState()
  if (current.tree?.modelEpoch !== tree.modelEpoch) return
  baseline = {
    epoch: tree.modelEpoch,
    rev: tree.rev,
    valuesRev,
    geoms: collectGeoms(geomsById),
    parms,
  }
}

export function clearManualEditBaseline(): void {
  baseline = null
  lastCapturedDiff = null
}

/** Compute compact (< 500 B) manual edit delta since the previous turn; undefined if unchanged. */
export async function captureManualEditDiff(): Promise<ManualEditDiff | undefined> {
  const { tree, geomsById, valuesRev } = useStore.getState()
  if (!tree || !tree.modelEpoch || tree.modelEpochValid === false) return undefined
  const epoch = tree.modelEpoch

  if (!baseline || baseline.epoch !== epoch) {
    await syncManualEditBaseline()
    lastCapturedDiff = null
    return undefined
  }
  if (baseline.rev === tree.rev && baseline.valuesRev === valuesRev) {
    lastCapturedDiff = null
    return undefined
  }

  const prev = baseline
  const currGeoms = collectGeoms(geomsById)
  const currParms = await readParmSnapshot(epoch)
  if (!currParms) return undefined

  const added: ManualGeomChange[] = []
  const removed: ManualGeomChange[] = []
  for (const [id, meta] of Object.entries(currGeoms)) {
    if (!prev.geoms[id]) added.push({ id, ...meta })
  }
  for (const [id, meta] of Object.entries(prev.geoms)) {
    if (!currGeoms[id]) removed.push({ id, ...meta })
  }

  const rawChanges: Array<{ id: string; name: string; old: number; val: number }> = []
  for (const [id, cur] of Object.entries(currParms)) {
    const oldEntry = prev.parms[id]
    if (!oldEntry) continue
    const tol = 1e-6 * Math.max(1, Math.abs(oldEntry.value), Math.abs(cur.value))
    if (Math.abs(cur.value - oldEntry.value) > tol) {
      rawChanges.push({ id, name: cur.name, old: roundCompact(oldEntry.value), val: roundCompact(cur.value) })
    }
  }

  // Advance baseline to the state observed at this user turn.
  baseline = { epoch, rev: tree.rev, valuesRev, geoms: currGeoms, parms: currParms }

  if (!added.length && !removed.length && !rawChanges.length) {
    lastCapturedDiff = null
    return undefined
  }

  rawChanges.sort((a, b) => parmPriority(a.name) - parmPriority(b.name) || a.name.localeCompare(b.name))
  const limitedChanges = rawChanges.slice(0, 12)
  const owners = await resolveParmOwners(
    epoch,
    currGeoms,
    new Set(limitedChanges.map(c => c.id)),
    limitedChanges.map(c => c.name),
  )

  const changedParms: ManualParmChange[] = limitedChanges.map(c => {
    const owner = owners.get(c.id)
    return {
      geom_id: owner?.geom_id ?? '',
      geom_name: owner?.geom_name ?? '',
      group: owner?.group ?? '',
      parm: boundText(c.name, 40),
      old: c.old,
      val: c.val,
    }
  })

  const diff: ManualEditDiff = {
    from_rev: prev.rev,
    to_rev: tree.rev,
    ...(added.length ? { added_geoms: added.slice(0, 6) } : {}),
    ...(removed.length ? { removed_geoms: removed.slice(0, 6) } : {}),
    ...(changedParms.length ? { changed_parms: changedParms } : {}),
    ...(rawChanges.length > limitedChanges.length ? { truncated: rawChanges.length - limitedChanges.length } : {}),
  }

  const fitted = fitBudget(diff)
  lastCapturedDiff = fitted
  return fitted
}

if (typeof window !== 'undefined') {
  ;(window as unknown as Record<string, unknown>).__webvspManualEditDiff = {
    syncBaseline: syncManualEditBaseline,
    captureDiff: captureManualEditDiff,
    lastDiff: () => lastCapturedDiff,
  }
}
