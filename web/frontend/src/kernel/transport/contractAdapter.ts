/**
 * Wire-boundary adapter for Frozen Shared Contracts A, B, C, and D.
 * Isolates backend protocol evolution here so domain/ and features/ always work against clean models.
 */
import { request } from '../../agent/httpClient'
import type { LedgerBlocker, ProjectLedger } from '../../agent/transport/ledgerClient'
import { translate, useLocale, type Locale } from '../../i18n'
import { utf8ByteLength } from '../../lib/packet'

function resolveLocale(locale?: Locale | boolean): Locale {
  if (typeof locale === 'boolean') return locale ? 'zh' : 'en'
  return locale ?? useLocale.getState().locale
}

/** Contract A: Cross-turn human-pinned parameter lock. */
export interface PinnedParm {
  geom_id: string
  geom_name: string
  group: string
  parm: string
  parm_id?: string
  value: number
  unit?: string
}

/** Contract C: Normalized parameter diff row (direct edit or AdvLink cascade). */
export interface CandidateParmDiffRow {
  geom_id: string
  geom_name: string
  group: string
  parm: string
  parm_id?: string
  old: number
  val: number
  unit?: string
  source: 'direct' | 'link_cascade' | 'unknown'
  link?: string
}

export type ConvergenceGrade = 'standard' | 'exploratory' | 'unconverged' | 'invalid' | 'unknown'

export interface CandidateConvergence {
  grade: ConvergenceGrade
  max_log10_residual?: number | null
}

/**
 * Capability gate for Contract A (`ui_context.pinned_parms`).
 * Enabled now that backend `UiContextIn` accepts `pinned_parms` and injects `<pinned_parameters>`.
 */
const BACKEND_SUPPORTS_PINNED_UI_CONTEXT = true

export function supportsPinnedUiContext(): boolean {
  return BACKEND_SUPPORTS_PINNED_UI_CONTEXT
}

export interface WirePinnedParm {
  geom_id: string
  geom_name: string
  group: string
  parm: string
  parm_id?: string
  value: number
  unit?: string
}

export function serializePinnedParmsForWire(pinned: readonly PinnedParm[]): WirePinnedParm[] {
  return pinned
    .filter((p) => p.geom_id && p.parm && Number.isFinite(p.value))
    .slice(0, 24)
    .map((p) => ({
      geom_id: clampStr(p.geom_id, 64),
      geom_name: clampStr(p.geom_name || p.geom_id, 64),
      group: clampStr(p.group || '', 48),
      parm: clampStr(p.parm, 64),
      ...(p.parm_id ? { parm_id: clampStr(p.parm_id, 64) } : {}),
      value: p.value,
      ...(p.unit ? { unit: clampStr(p.unit, 24) } : {}),
    }))
}

/**
 * Wire-safe ManualEditDiff matching backend `ManualEditDiffIn` / `ManualParmChangeIn`
 * (`ConfigDict(extra='forbid')`, <= 500 UTF-8 bytes).
 * Strips frontend-only fields (`parm_id`, `other_geoms`) until backend Schema enables them.
 */
export interface WireManualParmChange {
  geom_id: string
  geom_name: string
  group: string
  parm: string
  old: number
  val: number
}

export interface WireManualEditDiff {
  from_rev: number
  to_rev: number
  added_geoms?: Array<{ id: string; name: string; type: string }>
  removed_geoms?: Array<{ id: string; name: string; type: string }>
  changed_parms?: WireManualParmChange[]
  truncated?: number
}

const clampStr = (s: string, max: number) => Array.from(s).slice(0, max).join('')

export function serializeManualEditDiffForWire(raw: {
  from_rev: number
  to_rev: number
  added_geoms?: Array<{ id: string; name: string; type: string }>
  removed_geoms?: Array<{ id: string; name: string; type: string }>
  changed_parms?: Array<{
    geom_id: string
    geom_name: string
    group: string
    parm: string
    old: number
    val: number
  }>
  truncated?: number
} | undefined): WireManualEditDiff | undefined {
  if (!raw) return undefined
  const out: WireManualEditDiff = {
    from_rev: Math.max(0, Math.trunc(raw.from_rev)),
    to_rev: Math.max(0, Math.trunc(raw.to_rev)),
  }
  if (raw.added_geoms?.length) {
    out.added_geoms = raw.added_geoms.slice(0, 6).map((g) => ({
      id: clampStr(g.id, 64),
      name: clampStr(g.name, 64),
      type: clampStr(g.type, 32),
    }))
  }
  if (raw.removed_geoms?.length) {
    out.removed_geoms = raw.removed_geoms.slice(0, 6).map((g) => ({
      id: clampStr(g.id, 64),
      name: clampStr(g.name, 64),
      type: clampStr(g.type, 32),
    }))
  }
  if (raw.changed_parms?.length) {
    out.changed_parms = raw.changed_parms
      .filter((p) => p.parm && Number.isFinite(p.old) && Number.isFinite(p.val))
      .slice(0, 12)
      .map((p) => ({
        geom_id: clampStr(p.geom_id, 64),
        geom_name: clampStr(p.geom_name, 64),
        group: clampStr(p.group, 48),
        parm: clampStr(p.parm, 64),
        old: p.old,
        val: p.val,
      }))
    if (!out.changed_parms.length) delete out.changed_parms
  }
  if (typeof raw.truncated === 'number' && raw.truncated >= 1) {
    out.truncated = Math.trunc(raw.truncated)
  }

  // Enforce backend ManualEditDiffIn 500-byte UTF-8 ceiling with headroom for Python float formatting (e.g. 10 -> 10.0)
  const fits = () => utf8ByteLength(JSON.stringify(out)) <= 440
  let dropped = out.truncated ?? 0
  while (out.changed_parms && out.changed_parms.length > 1 && !fits()) {
    out.changed_parms.pop()
    dropped++
    out.truncated = dropped
  }
  while (out.added_geoms && out.added_geoms.length > 1 && !fits()) {
    out.added_geoms.pop()
    dropped++
    out.truncated = dropped
  }
  while (out.removed_geoms && out.removed_geoms.length > 1 && !fits()) {
    out.removed_geoms.pop()
    dropped++
    out.truncated = dropped
  }
  if (!fits() && out.changed_parms?.length) {
    dropped += out.changed_parms.length
    delete out.changed_parms
    out.truncated = dropped
  }
  return fits() ? out : undefined
}

/** Contract B: Approval submission supporting optional redirect `reason`, fresh `ui_context`, and post-refresh `browser_session_id`. */
export function decideApprovalWithReason(
  approvalId: string,
  approved: boolean,
  scope: 'once' | 'thread' | 'project' = 'once',
  reason?: string,
  uiContext?: Record<string, unknown>,
  browserSessionId?: string,
) {
  const trimmed = reason?.trim()
  return request<{ approval: { status: string }; grant: { id: string } | null }>(
    `/api/agent3/approvals/${approvalId}`,
    {
      method: 'POST',
      body: JSON.stringify({
        approved,
        scope,
        ...(browserSessionId ? { browser_session_id: browserSessionId } : {}),
        ...(trimmed ? { reason: trimmed } : {}),
        ...(uiContext ? { ui_context: uiContext } : {}),
      }),
    },
  )
}

/** Contract C: Normalize readback[], parm_diff[], and adv_link_readback[] into unified CandidateParmDiffRow[]. */
export function normalizeParmDiff(raw: {
  parm_diff?: unknown
  readback?: unknown
  adv_link_readback?: unknown
}): CandidateParmDiffRow[] {
  const out: CandidateParmDiffRow[] = []
  const seen = new Map<string, CandidateParmDiffRow>()
  const pushUnique = (row: CandidateParmDiffRow) => {
    const key = row.parm_id || `${row.geom_id}:${row.group}:${row.parm}`
    if (!Number.isFinite(row.old) || !Number.isFinite(row.val) || row.old === row.val) return
    const prior = seen.get(key)
    if (prior) {
      if (prior.source !== row.source || prior.old !== row.old || prior.val !== row.val ||
        (prior.link && row.link && prior.link !== row.link)) {
        prior.source = 'unknown'
        delete prior.link
      }
      return
    }
    seen.set(key, row)
    out.push(row)
  }

  if (Array.isArray(raw.parm_diff)) {
    for (const item of raw.parm_diff) {
      if (!item || typeof item !== 'object') continue
      const row = item as Record<string, unknown>
      if (typeof row.parm !== 'string' || typeof row.old !== 'number' || typeof row.val !== 'number') continue
      pushUnique({
        geom_id: typeof row.geom_id === 'string' ? row.geom_id : '',
        geom_name: typeof row.geom_name === 'string' ? row.geom_name : '',
        group: typeof row.group === 'string' ? row.group : '',
        parm: row.parm,
        ...(typeof row.parm_id === 'string' ? { parm_id: row.parm_id } : {}),
        old: row.old,
        val: row.val,
        ...(typeof row.unit === 'string' ? { unit: row.unit } : {}),
        source: row.source === 'link_cascade' || row.source === 'unknown' ? row.source : 'direct',
        ...(typeof row.link === 'string' ? { link: row.link } : {}),
      })
    }
  }

  if (Array.isArray(raw.readback)) {
    for (const entry of raw.readback) {
      if (!entry || typeof entry !== 'object') continue
      const geom = entry as Record<string, unknown>
      const geomId = typeof geom.geometry_id === 'string' ? geom.geometry_id : ''
      const geomName = typeof geom.geometry_name === 'string' ? geom.geometry_name : geomId
      const params = Array.isArray(geom.parameters) ? geom.parameters : []
      for (const p of params) {
        if (!p || typeof p !== 'object') continue
        const rec = p as Record<string, unknown>
        const name = typeof rec.name === 'string' ? rec.name : typeof rec.parameter_ref === 'string' ? rec.parameter_ref : ''
        const prev = typeof rec.previous === 'number' ? rec.previous : null
        const actual = typeof rec.actual === 'number' ? rec.actual : null
        if (!name || prev === null || actual === null || Math.abs(actual - prev) < 1e-9) continue
        pushUnique({
          geom_id: geomId,
          geom_name: geomName,
          group: typeof rec.group === 'string' ? rec.group : '',
          parm: name,
          ...(typeof rec.parameter_ref === 'string' ? { parm_id: rec.parameter_ref } : {}),
          old: prev,
          val: actual,
          source: 'direct',
        })
      }
    }
  }

  if (Array.isArray(raw.adv_link_readback)) {
    for (const item of raw.adv_link_readback) {
      if (!item || typeof item !== 'object') continue
      const rec = item as Record<string, unknown>
      const name = typeof rec.name === 'string' ? rec.name : typeof rec.var === 'string' ? rec.var : ''
      const val = typeof rec.value === 'number' ? rec.value : null
      const prev = typeof rec.previous === 'number' ? rec.previous : null
      if (!name || val === null || prev === null || Math.abs(val - prev) < 1e-9) continue
      pushUnique({
        geom_id: typeof rec.container_id === 'string' ? rec.container_id : '',
        geom_name: typeof rec.container_name === 'string' && rec.container_name ? rec.container_name : (typeof rec.link === 'string' ? rec.link : ''),
        group: typeof rec.group === 'string' ? rec.group : '',
        parm: name,
        ...(typeof rec.parameter_ref === 'string' ? { parm_id: rec.parameter_ref } : {}),
        old: prev,
        val,
        source: rec.source === 'unknown' ? 'unknown' : 'link_cascade',
        ...(typeof rec.link === 'string' ? { link: rec.link } : {}),
      })
    }
  }
  return out
}

export type GateAlignmentStatus = 'unconfigured' | 'pending_verification' | 'aligned'

export interface NormalizedGate {
  alignment: GateAlignmentStatus
  totalSpecs: number
  passedSpecs: number
  hardFailures: Array<{ specId: string; name: string; line: string }>
  staleOrUnverifiedCount: number
  primaryReason: string
}

/** Contract D: Hash-aligned gate evaluation (NEVER borrows old candidate's gate!). */
export function evaluateHashAlignedGate(
  ledger: ProjectLedger | null,
  candidateSha: string | null,
  locale?: Locale | boolean,
): NormalizedGate {
  const resolved = resolveLocale(locale)
  const specs = Object.values(ledger?.specs ?? {})
  if (!ledger || specs.length === 0) {
    return {
      alignment: 'unconfigured',
      totalSpecs: 0,
      passedSpecs: 0,
      hardFailures: [],
      staleOrUnverifiedCount: 0,
      primaryReason: '',
    }
  }

  const ledgerSha = ledger.baseline?.snapshot_sha256 ?? null
  if (candidateSha && (!ledgerSha || ledgerSha !== candidateSha)) {
    return {
      alignment: 'pending_verification',
      totalSpecs: specs.length,
      passedSpecs: 0,
      hardFailures: [],
      staleOrUnverifiedCount: specs.length,
      primaryReason: translate('card.gate.pendingVerification', undefined, resolved),
    }
  }

  const hardFailures: Array<{ specId: string; name: string; line: string }> = []
  let staleOrUnverifiedCount = 0

  for (const blocker of ledger.blocking ?? []) {
    const status = String(blocker.status || 'unverified')
    if (status === 'fail') {
      hardFailures.push({
        specId: blocker.spec_id,
        name: blocker.name ?? ledger.specs[blocker.spec_id]?.name ?? blocker.spec_id,
        line: formatBlockerLine(blocker, ledger, resolved),
      })
    } else {
      staleOrUnverifiedCount++
    }
  }

  const passedSpecs = specs.filter((spec) => ledger.evidence[spec.id]?.status === 'pass').length
  const primaryReason =
    hardFailures[0]?.line ??
    (staleOrUnverifiedCount > 0
      ? translate('card.gate.unverifiedCount', { count: staleOrUnverifiedCount }, resolved)
      : '')

  return {
    alignment: 'aligned',
    totalSpecs: specs.length,
    passedSpecs,
    hardFailures,
    staleOrUnverifiedCount,
    primaryReason,
  }
}

function formatBlockerLine(blocker: LedgerBlocker, ledger: ProjectLedger, locale: Locale): string {
  const spec = ledger.specs[blocker.spec_id]
  const name = blocker.name ?? spec?.name ?? blocker.spec_id
  const unit = blocker.unit ?? spec?.unit ?? ''
  if (typeof blocker.margin === 'number' && Number.isFinite(blocker.margin) && blocker.margin < 0) {
    const over = Math.abs(blocker.margin)
    const fmtOver = Number(over.toPrecision(3))
    return translate('card.gate.overLimit', { name, over: fmtOver, unit }, locale)
  }
  const ev = ledger.evidence[blocker.spec_id]
  if (ev?.margins) {
    const neg = Object.values(ev.margins).find((m) => typeof m === 'number' && m < 0)
    if (typeof neg === 'number') {
      const fmtOver = Number(Math.abs(neg).toPrecision(3))
      return translate('card.gate.overLimit', { name, over: fmtOver, unit }, locale)
    }
  }
  return blocker.reason || translate('card.gate.violated', { name }, locale)
}

export type RuntimeErrorKind =
  | 'OUTCOME_UNKNOWN'
  | 'PINNED_PARM_VIOLATED'
  | 'LIVE_APPLY_REQUIRES_NATIVE_OPEN'
  | 'STALE_BASE'
  | 'HOST_OFFLINE'
  | 'TASK_BUDGET'
  | 'GENERIC'

export function classifyRuntimeErrorCode(raw: unknown): RuntimeErrorKind {
  const text = typeof raw === 'string' ? raw : raw instanceof Error ? raw.message : JSON.stringify(raw ?? '')
  if (/OUTCOME_UNKNOWN/i.test(text)) return 'OUTCOME_UNKNOWN'
  if (/PINNED_PARM_VIOLATED/i.test(text)) return 'PINNED_PARM_VIOLATED'
  if (/LIVE_APPLY_REQUIRES_NATIVE_OPEN|UNSAFE_SCRIPT_CONTEXT|SCRIPT_REENTRY_BLOCKED/i.test(text)) {
    return 'LIVE_APPLY_REQUIRES_NATIVE_OPEN'
  }
  if (/STALE_BASE|STALE_MODEL/i.test(text)) return 'STALE_BASE'
  if (/HOST_OFFLINE|ISOLATED_INTERRUPTED|Failed to fetch|NetworkError/i.test(text)) return 'HOST_OFFLINE'
  if (/TASK_BUDGET|budget/i.test(text)) return 'TASK_BUDGET'
  return 'GENERIC'
}
