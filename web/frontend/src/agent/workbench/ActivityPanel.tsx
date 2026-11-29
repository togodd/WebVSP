import { fmtArgs } from './presentation'
import type { AgentThreadController } from './useAgentThread'
export function ActivityPanel({
  controller,
}: {
  controller: AgentThreadController
}) {
  const { l, activityFilter, setActivityFilter, filteredActivity } = controller
  return (
    <>
      <div
        className="wb-activity-filter"
        role="group"
        aria-label={l('筛选活动', 'Filter activity')}
      >
        {(
          [
            ['all', l('全部', 'All')],
            ['tools', l('工具', 'Tools')],
            ['approvals', l('审批', 'Approvals')],
            ['errors', l('错误', 'Errors')],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            className={activityFilter === id ? 'is-active' : ''}
            aria-pressed={activityFilter === id}
            onClick={() => setActivityFilter(id)}
          >
            {label}
          </button>
        ))}
      </div>
      <div className="wb-activity">
        {filteredActivity.map((event) => (
          <div key={event.seq} className="wb-activity-row">
            <span className="wb-note">#{event.seq}</span>
            <b>{event.type}</b>
            <span>
              {event.type === 'tool_call'
                ? `${event.payload.tool} ${fmtArgs((event.payload.args ?? {}) as Record<string, unknown>)}`
                : String(
                    event.payload.summary ??
                      event.payload.content ??
                      event.payload.message ??
                      '',
                  ).slice(0, 140)}
            </span>
          </div>
        ))}
        {!filteredActivity.length && (
          <p className="wb-empty">
            {l('没有符合筛选的事件', 'No matching events')}
          </p>
        )}
      </div>
    </>
  )
}
