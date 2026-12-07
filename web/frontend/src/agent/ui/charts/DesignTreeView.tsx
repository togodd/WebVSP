/** Pure CSS/SVG Design Tree Lineage View with branch comparison and one-click rollback. */
import { useMemo, useState } from 'react'
import { convertFromSi, displayUnit, useUnitStore } from '../../../domain/units/unitSystem'
import type { LedgerDesignTreeNode } from '../../transport/ledgerClient'

function fmtNum(v: unknown, digits = 4): string {
  return typeof v === 'number' && Number.isFinite(v) ? Number(v.toPrecision(digits)).toString() : '—'
}

interface PositionedNode {
  node: LedgerDesignTreeNode
  depth: number
  row: number
  parentRow: number | null
}

function layoutTree(nodes: LedgerDesignTreeNode[]): PositionedNode[] {
  const byId = new Map(nodes.map(n => [n.candidate_ref, n]))
  const children = new Map<string, LedgerDesignTreeNode[]>()
  const roots: LedgerDesignTreeNode[] = []
  for (const node of nodes) {
    const pid = node.parent_candidate_id
    if (pid && pid !== node.candidate_ref && byId.has(pid)) {
      const list = children.get(pid) ?? []
      list.push(node)
      children.set(pid, list)
    } else {
      roots.push(node)
    }
  }
  const positioned: PositionedNode[] = []
  const visited = new Set<string>()
  const walk = (node: LedgerDesignTreeNode, depth: number, parentRow: number | null) => {
    if (visited.has(node.candidate_ref)) return
    visited.add(node.candidate_ref)
    const row = positioned.length
    positioned.push({ node, depth, row, parentRow })
    for (const child of children.get(node.candidate_ref) ?? []) {
      walk(child, Math.min(depth + 1, 5), row)
    }
  }
  for (const r of roots) walk(r, 0, null)
  for (const n of nodes) if (!visited.has(n.candidate_ref)) walk(n, 0, null)
  return positioned
}

const COMPARE_METRICS: Array<{ key: string; label: string; pct?: boolean }> = [
  { key: 'mass_kg', label: 'Mass (kg)' },
  { key: 'bref', label: 'Span' },
  { key: 'sref', label: 'Sref' },
  { key: 'cd0', label: 'CD0' },
  { key: 'cd_total', label: 'CD' },
  { key: 'cl', label: 'CL' },
  { key: 'ld', label: 'L/D' },
  { key: 'static_margin', label: 'SM (%)', pct: true },
]

export function DesignTreeView({
  nodes,
  activeRef,
  onRollback,
  onPreviewCandidate,
  onCompareCandidates,
  l,
}: {
  nodes: LedgerDesignTreeNode[]
  activeRef?: string | null
  onRollback?: (candidateRef: string) => Promise<void>
  onPreviewCandidate?: (candidateRef: string) => Promise<void>
  onCompareCandidates?: (refA: string, refB: string, labelA?: string, labelB?: string) => Promise<void>
  l: (cn: string, en: string) => string
}) {
  const unitSystem = useUnitStore((s) => s.system)
  const [selected, setSelected] = useState<string[]>([])
  const [busyRef, setBusyRef] = useState<string | null>(null)
  const positioned = useMemo(() => layoutTree(nodes), [nodes])

  if (!positioned.length) return null

  const toggleSelect = (ref: string) => {
    setSelected(prev => {
      if (prev.includes(ref)) return prev.filter(x => x !== ref)
      if (prev.length >= 2) return [prev[1], ref]
      return [...prev, ref]
    })
  }

  const nodeA = selected.length === 2 ? nodes.find(n => n.candidate_ref === selected[0]) : undefined
  const nodeB = selected.length === 2 ? nodes.find(n => n.candidate_ref === selected[1]) : undefined

  const rowHeight = 46
  const svgHeight = positioned.length * rowHeight

  return (
    <div className="wb-led-tree" data-testid="wb-design-tree">
      <div className="wb-led-tree-hint">
        {l('点击任意两个节点直达对比；可一键回滚/切换分支基线。', 'Click any two nodes to compare; rollback or switch active baseline in one click.')}
      </div>
      <div className="wb-led-tree-body" style={{ position: 'relative' }}>
        <svg
          className="wb-led-tree-edges"
          width="100%"
          height={svgHeight}
          style={{ position: 'absolute', inset: 0, pointerEvents: 'none' }}
          aria-hidden="true"
        >
          {positioned.map(item => {
            if (item.parentRow === null) return null
            const parent = positioned[item.parentRow]
            const x1 = 10 + parent.depth * 18
            const y1 = parent.row * rowHeight + rowHeight / 2
            const x2 = 10 + item.depth * 18
            const y2 = item.row * rowHeight + rowHeight / 2
            return (
              <path
                key={`${parent.node.candidate_ref}->${item.node.candidate_ref}`}
                d={`M${x1},${y1} L${x1},${y2} L${x2},${y2}`}
                fill="none"
                stroke="currentColor"
                strokeOpacity="0.32"
                strokeWidth="1.5"
              />
            )
          })}
        </svg>

        <ul className="wb-led-tree-list">
          {positioned.map(({ node, depth }) => {
            const isActive = node.candidate_ref === activeRef
            const isPicked = selected.includes(node.candidate_ref)
            const m = node.metrics ?? {}
            const sm = typeof m.static_margin === 'number' ? `${(m.static_margin * 100).toFixed(1)}%` : null
            return (
              <li
                key={node.candidate_ref}
                className={`wb-led-tree-node${isActive ? ' is-active' : ''}${isPicked ? ' is-selected' : ''}`}
                style={{ paddingLeft: `${22 + depth * 18}px`, minHeight: `${rowHeight - 4}px` }}
                data-testid={`wb-tree-node-${node.candidate_ref}`}
                data-active={isActive ? 'true' : 'false'}
                onClick={() => toggleSelect(node.candidate_ref)}
              >
                <span className="wb-led-tree-dot" aria-hidden="true" />
                <div className="wb-led-tree-main">
                  <div className="wb-led-tree-title">
                    <b>{node.label || node.candidate_ref.slice(0, 10)}</b>
                    <code>#{node.snapshot_sha256.slice(0, 7)}</code>
                    {isActive && <span className="wb-led-pill is-pass">{l('当前基线', 'Active')}</span>}
                    {isPicked && (
                      <span className="wb-led-pill is-unverified">
                        {selected[0] === node.candidate_ref ? 'A' : 'B'}
                      </span>
                    )}
                  </div>
                  <div className="wb-led-tree-meta">
                    {node.decision_note && <span className="wb-led-tree-note">{node.decision_note}</span>}
                    {m.ld != null && <code>L/D={fmtNum(m.ld, 3)}</code>}
                    {m.mass_kg != null && <code>M={fmtNum(m.mass_kg, 3)}kg</code>}
                    {m.cd_total != null && <code>CD={fmtNum(m.cd_total, 4)}</code>}
                    {sm && <code>SM={sm}</code>}
                  </div>
                </div>
                <div className="wb-led-tree-actions" onClick={e => e.stopPropagation()}>
                  {onPreviewCandidate && (
                    <button
                      type="button"
                      className="wb-ghost"
                      onClick={() => void onPreviewCandidate(node.candidate_ref)}
                      title={l('在 3D 视口预览', 'Preview in 3D viewport')}
                    >
                      3D
                    </button>
                  )}
                  {onRollback && !isActive && (
                    <button
                      type="button"
                      className="wb-ghost"
                      disabled={busyRef === node.candidate_ref}
                      data-testid={`wb-tree-rollback-${node.candidate_ref}`}
                      onClick={async () => {
                        setBusyRef(node.candidate_ref)
                        try {
                          await onRollback(node.candidate_ref)
                        } finally {
                          setBusyRef(null)
                        }
                      }}
                    >
                      {busyRef === node.candidate_ref ? '…' : l('切换回滚', 'Rollback')}
                    </button>
                  )}
                </div>
              </li>
            )
          })}
        </ul>
      </div>

      {nodeA && nodeB && (
        <div className="wb-led-tree-diff" data-testid="wb-design-tree-diff">
          <div className="wb-led-card-head">
            <span>
              {l('节点对比', 'Node Diff')}: <code>{nodeA.label || nodeA.candidate_ref.slice(0, 8)}</code> → <code>{nodeB.label || nodeB.candidate_ref.slice(0, 8)}</code>
            </span>
            <div style={{ display: 'inline-flex', gap: 6 }}>
              {onCompareCandidates && (
                <button
                  type="button"
                  className="wb-ghost"
                  data-testid="wb-design-tree-compare-3d"
                  disabled={busyRef === 'compare_ab'}
                  onClick={() => {
                    setBusyRef('compare_ab')
                    void onCompareCandidates(
                      nodeA.candidate_ref,
                      nodeB.candidate_ref,
                      nodeA.label || nodeA.candidate_ref.slice(0, 8),
                      nodeB.label || nodeB.candidate_ref.slice(0, 8),
                    ).finally(() => setBusyRef(null))
                  }}
                >
                  {busyRef === 'compare_ab' ? l('加载中…', 'Loading…') : l('3D 叠加对比', '3D Overlay A vs B')}
                </button>
              )}
              <button type="button" className="wb-ghost" onClick={() => setSelected([])}>
                {l('清除', 'Clear')}
              </button>
            </div>
          </div>
          <table className="wb-led-table">
            <thead>
              <tr>
                <th>{l('指标', 'Metric')}</th>
                <th>A</th>
                <th>B</th>
                <th>Δ</th>
              </tr>
            </thead>
            <tbody>
              {COMPARE_METRICS.map(({ key, label, pct }) => {
                const vaRaw = nodeA.metrics?.[key]
                const vbRaw = nodeB.metrics?.[key]
                if (typeof vaRaw !== 'number' && typeof vbRaw !== 'number') return null
                const siUnit = key === 'mass_kg' ? 'kg' : key === 'bref' ? 'm' : key === 'sref' ? 'm^2' : ''
                const va = typeof vaRaw === 'number' ? (siUnit ? convertFromSi(vaRaw, siUnit, unitSystem).value : vaRaw) : undefined
                const vb = typeof vbRaw === 'number' ? (siUnit ? convertFromSi(vbRaw, siUnit, unitSystem).value : vbRaw) : undefined
                const scale = pct ? 100 : 1
                const delta = typeof va === 'number' && typeof vb === 'number' ? (vb - va) * scale : null
                const dispLabel = siUnit ? `${label.replace(/\s*\([^)]*\)/, '')} (${displayUnit(siUnit, unitSystem)})` : label
                return (
                  <tr key={key}>
                    <td>{dispLabel}</td>
                    <td><code>{typeof va === 'number' ? fmtNum(va * scale, 4) : '—'}</code></td>
                    <td><code>{typeof vb === 'number' ? fmtNum(vb * scale, 4) : '—'}</code></td>
                    <td><code>{delta !== null ? `${delta >= 0 ? '+' : ''}${fmtNum(delta, 3)}` : '—'}</code></td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      )}
    </div>
  )
}
