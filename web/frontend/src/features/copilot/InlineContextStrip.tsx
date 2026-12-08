/**
 * Minimalist Single-Line Context Strip directly above the AI Composer:
 * - Zero footprint (renders null) when there are no manual edits, no pinned parameters,
 *   and no stale candidate.
 * - Combines added/removed components, clickable 1-click-pin manual edits, pinned locks,
 *   and stale recompute action into ONE compact horizontal row (height 28px).
 */
import { useAgentStore } from '../../domain/agent/agentStore'
import { pinKey, useRelayStore } from '../../domain/relay/relayStore'
import { useLocale } from '../../i18n'

export function InlineContextStrip({ staleCandidate }: { staleCandidate: boolean }) {
  const zh = useLocale((s) => s.locale === 'zh')
  const sendTurn = useAgentStore((s) => s.sendTurn)
  const runActive = useAgentStore((s) => s.runActive)
  const stopping = useAgentStore((s) => s.stopping)
  const previewDiff = useRelayStore((s) => s.previewDiff)
  const pinned = useRelayStore((s) => s.pinned)
  const togglePin = useRelayStore((s) => s.togglePin)
  const removePin = useRelayStore((s) => s.removePin)

  const changedParms = previewDiff?.changed_parms ?? []
  const addedGeoms = previewDiff?.added_geoms ?? []
  const removedGeoms = previewDiff?.removed_geoms ?? []
  const pinnedList = Object.entries(pinned)
  const manualCount = changedParms.length + addedGeoms.length + removedGeoms.length

  if (manualCount === 0 && pinnedList.length === 0 && !staleCandidate) {
    return null
  }

  return (
    <div className="inline-ctx-strip" data-testid="relay-bar">
      <div className="inline-ctx-scroll">
        {addedGeoms.map((g) => (
          <span
            key={`add:${g.id}`}
            className="inline-ctx-chip is-edit"
            title={zh ? '手动新增部件' : 'Added component'}
          >
            <span>+</span>
            <span>{g.name}</span>
          </span>
        ))}

        {removedGeoms.map((g) => (
          <span
            key={`rem:${g.id}`}
            className="inline-ctx-chip is-edit"
            title={zh ? '手动删除部件' : 'Removed component'}
          >
            <span>−</span>
            <span>{g.name}</span>
          </span>
        ))}

        {changedParms.map((p, idx) => {
          const key = pinKey(p.geom_id, p.parm, p.group)
          const isPinned = Boolean(pinned[key])
          const reactKey = p.parm_id
            ? `edit:${p.parm_id}`
            : `edit:${p.geom_id}:${p.group}:${p.parm}:${idx}`
          return (
            <button
              key={reactKey}
              type="button"
              className={`inline-ctx-chip${isPinned ? ' is-pinned' : ' is-edit'}`}
              title={
                isPinned
                  ? zh
                    ? '已锁定 · 单击解锁'
                    : 'Pinned · Click to unpin'
                  : zh
                    ? '手动改动 · 单击锁定禁止 AI 修改'
                    : 'Manual edit · Click to pin'
              }
              onClick={() =>
                togglePin({
                  geom_id: p.geom_id,
                  geom_name: p.geom_name || p.geom_id,
                  group: p.group,
                  parm: p.parm,
                  parm_id: p.parm_id,
                  value: p.val,
                })
              }
            >
              <span>{isPinned ? '🔒' : '✎'}</span>
              <span>
                {p.geom_name ? `${p.geom_name}.` : ''}
                {p.group ? `${p.group}.` : ''}
                {p.parm} {p.old}→{p.val}
              </span>
            </button>
          )
        })}

        {pinnedList
          .filter(([k]) => !changedParms.some((p) => pinKey(p.geom_id, p.parm, p.group) === k))
          .map(([key, item]) => (
            <button
              key={key}
              type="button"
              className="inline-ctx-chip is-pinned"
              title={zh ? '已锁定 · 点击解除锁定' : 'Pinned · Click to unpin'}
              onClick={() => removePin(key)}
            >
              <span>🔒</span>
              <span>
                {item.geom_name}.{item.group ? `${item.group}.` : ''}
                {item.parm}={item.value}
              </span>
              <span className="inline-ctx-x">×</span>
            </button>
          ))}
      </div>

      {staleCandidate && (
        <button
          type="button"
          className="inline-ctx-recompute"
          disabled={runActive || stopping}
          onClick={() =>
            void sendTurn(
              zh
                ? '我已手动调整了实时模型参数，请冻结最新实时模型，保留我的手工修改与锁定参数，按上一轮相同的分析范围重新应用此前的候选改动（不要追加未请求的求解）。'
                : 'I manually edited the live model. Please freeze the updated live model, preserve my manual edits and pinned parameters, and reapply the previous candidate changes using the same analysis scope as before (do not add unrequested solver runs).',
            )
          }
        >
          {zh ? '重算' : 'Recompute'}
        </button>
      )}
    </div>
  )
}
