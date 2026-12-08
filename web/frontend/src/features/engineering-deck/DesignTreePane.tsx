import { useState } from 'react'
import { useAgent } from '../../agent/store'
import { FidelityDisclosure } from '../../design-system/FidelityDisclosure'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { useT } from '../../i18n'
import { overlayProjectCandidates, previewProjectCandidate } from '../../kernel/transport/candidateArtifacts'
import { DesignTreeView } from './charts/DesignTreeView'
import { downloadCsv } from './deckExport'

export function DesignTreePane() {
  const t = useT()
  const ledger = useLedgerStore((s) => s.ledger)
  const loading = useLedgerStore((s) => s.loading)
  const storeError = useLedgerStore((s) => s.error)
  const refresh = useLedgerStore((s) => s.refresh)
  const rollback = useLedgerStore((s) => s.rollback)
  const projectId = useAgent((s) => s.projectId)
  const [actionError, setActionError] = useState<string | null>(null)

  const nodes = ledger?.design_tree ?? []

  const wrap = async (fn: () => Promise<void>) => {
    setActionError(null)
    try {
      await fn()
    } catch (e) {
      setActionError(e instanceof Error ? e.message : String(e))
    }
  }

  return (
    <div data-testid="design-tree-pane">
      <div className="envelopes-toolbar">
        <span>{t('deck.tree.toolbar')}</span>
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          {nodes.length > 0 && (
            <Button
              variant="ghost"
              size="xs"
              data-testid="export-design-tree-csv"
              onClick={() =>
                downloadCsv(
                  ['CandidateRef', 'Label', 'ParentRef', 'LengthUnit', 'Mass_kg', 'LD', 'StaticMargin', 'DecisionNote'],
                  nodes.map((n) => [
                    n.candidate_ref,
                    n.label ?? '',
                    n.parent_candidate_id ?? '',
                    n.length_unit ?? '',
                    n.metrics?.mass_kg ?? '',
                    n.metrics?.ld ?? '',
                    n.metrics?.static_margin ?? '',
                    n.decision_note ?? '',
                  ]),
                  'design-tree.csv',
                )
              }
            >
              CSV
            </Button>
          )}
          {projectId && (
            <Button
              variant="ghost"
              size="xs"
              disabled={loading}
              data-testid="wb-ledger-refresh"
              onClick={() => void refresh(projectId)}
            >
              {loading ? t('deck.common.refreshing') : t('deck.tree.refresh')}
            </Button>
          )}
        </div>
      </div>

      {(storeError || actionError) && (
        <div className="deck-error" style={{ margin: '4px 12px' }}>
          {storeError || actionError}
        </div>
      )}

      {!nodes.length ? (
        <div className="deck-empty">{t('deck.tree.empty')}</div>
      ) : (
        <div style={{ padding: 12 }}>
          <DesignTreeView
            nodes={nodes}
            activeRef={ledger?.baseline?.snapshot_ref}
            onPreviewCandidate={
              projectId
                ? (candidateRef) => wrap(() => previewProjectCandidate(projectId, candidateRef).then(() => undefined))
                : undefined
            }
            onCompareCandidates={
              projectId
                ? (refA, refB, labelA, labelB) =>
                    wrap(() =>
                      overlayProjectCandidates(projectId, [
                        { ref: refA, label: labelA },
                        { ref: refB, label: labelB },
                      ]).then(() => undefined),
                    )
                : undefined
            }
            onRollback={
              projectId
                ? (candidateRef) => wrap(() => rollback(projectId, candidateRef).then(() => undefined))
                : undefined
            }
          />
          {ledger?.buildup?.fidelity && (
            <div style={{ marginTop: 8 }}>
              <FidelityDisclosure fidelity={ledger.buildup.fidelity} compact />
            </div>
          )}
        </div>
      )}
    </div>
  )
}
