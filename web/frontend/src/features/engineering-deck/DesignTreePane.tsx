import { useAgent } from '../../agent/store'
import { DesignTreeView } from '../../agent/ui/LedgerCharts'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { useLocale } from '../../i18n'
import { overlayProjectCandidates, previewProjectCandidate } from '../../kernel/transport/candidateArtifacts'

export function DesignTreePane() {
  const zh = useLocale((s) => s.locale === 'zh')
  const ledger = useLedgerStore((s) => s.ledger)
  const loading = useLedgerStore((s) => s.loading)
  const refresh = useLedgerStore((s) => s.refresh)
  const rollback = useLedgerStore((s) => s.rollback)
  const projectId = useAgent((s) => s.projectId)
  const l = (cn: string, en: string) => (zh ? cn : en)

  const nodes = ledger?.design_tree ?? []

  return (
    <div data-testid="design-tree-pane">
      <div className="envelopes-toolbar">
        <span>{l('设计谱系分支 · 勾选两节点对比指标，支持 3D 预览与显式回退基线', 'Design lineage · Select 2 nodes to compare, preview in 3D, or rollback baseline')}</span>
        {projectId && (
          <Button
            variant="ghost"
            size="xs"
            disabled={loading}
            data-testid="wb-ledger-refresh"
            onClick={() => void refresh(projectId)}
          >
            {loading ? l('刷新中…', 'Refreshing…') : l('刷新谱系', 'Refresh')}
          </Button>
        )}
      </div>

      {!nodes.length ? (
        <div className="deck-empty">
          {l(
            '当前项目尚无设计谱系记录。每次候选验证与基线冻结后，可在此对比 A/B 分支、在 3D 视口预览历史节点或显式回退基线。',
            'No design lineage nodes recorded yet. Validated candidates and frozen baselines appear here for A/B comparison, 3D preview, and rollback.',
          )}
        </div>
      ) : (
        <div style={{ padding: 12 }}>
          <DesignTreeView
            nodes={nodes}
            activeRef={ledger?.baseline?.snapshot_ref}
            onPreviewCandidate={
              projectId
                ? async (candidateRef) => {
                    await previewProjectCandidate(projectId, candidateRef)
                  }
                : undefined
            }
            onCompareCandidates={
              projectId
                ? async (refA, refB, labelA, labelB) => {
                    await overlayProjectCandidates(projectId, [
                      { ref: refA, label: labelA },
                      { ref: refB, label: labelB },
                    ])
                  }
                : undefined
            }
            onRollback={
              projectId
                ? async (candidateRef) => {
                    await rollback(projectId, candidateRef)
                  }
                : undefined
            }
            l={l}
          />
        </div>
      )}
    </div>
  )
}
