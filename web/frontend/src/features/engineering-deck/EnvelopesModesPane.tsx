import { agentBase } from '../../agent/httpClient'
import { useAgent } from '../../agent/store'
import { ledgerClient } from '../../agent/transport/ledgerClient'
import {
  CgPotatoSvg,
  ConstraintEnvelopeSvg,
  DynamicsModesView,
  SpanwiseLoadSvg,
  TradeoffComparisonView,
  VnEnvelopeSvg,
} from '../../agent/ui/LedgerCharts'
import { focusGeomEditor } from '../../api/wasmEngine'
import { Button } from '../../design-system/primitives'
import { useLedgerStore } from '../../domain/ledger/ledgerStore'
import { useLocale } from '../../i18n'
import {
  openProjectAdbArtifact,
  previewProjectCandidate,
} from '../../kernel/transport/candidateArtifacts'
import { useLayoutStore } from '../../shell/layoutStore'

export function EnvelopesModesPane() {
  const zh = useLocale((s) => s.locale === 'zh')
  const ledger = useLedgerStore((s) => s.ledger)
  const loading = useLedgerStore((s) => s.loading)
  const refresh = useLedgerStore((s) => s.refresh)
  const projectId = useAgent((s) => s.projectId)
  const l = (cn: string, en: string) => (zh ? cn : en)

  const cgPotato = ledger?.loads_weight?.cg_potato ?? null
  const vnEnvelope = ledger?.loads_weight?.vn_envelope ?? null
  const tradeoff = ledger?.tradeoff ?? null

  const hasAny = Boolean(
    ledger?.weight_balance ||
      cgPotato ||
      vnEnvelope ||
      ledger?.dynamics ||
      ledger?.buildup?.spanwise_profile?.length ||
      ledger?.constraint_envelope ||
      tradeoff,
  )

  return (
    <div data-testid="envelopes-modes-pane">
      <div className="envelopes-toolbar">
        <span>
          {l(
            '重心包线、V-n 过载、展向载荷、约束包线、动态模态与 Pareto 权衡',
            'CG Potato, V-n, Spanwise Lift, Constraint Envelope, Dynamics & Pareto Tradeoff',
          )}
        </span>
        <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
          {projectId && (
            <>
              <Button
                variant="ghost"
                size="xs"
                disabled={loading}
                data-testid="wb-ledger-refresh"
                onClick={() => void refresh(projectId)}
              >
                {loading ? l('刷新中…', 'Refreshing…') : l('刷新账本', 'Refresh')}
              </Button>
              <Button
                variant="ghost"
                size="xs"
                onClick={() =>
                  window.open(
                    `${agentBase()}${ledgerClient.reviewPackageUrl(projectId)}`,
                    '_blank',
                    'noopener,noreferrer',
                  )
                }
              >
                {l('导出工程评审包 (.zip)', 'Export Review Package (.zip)')}
              </Button>
            </>
          )}
        </div>
      </div>

      {!hasAny ? (
        <div className="deck-empty">
          {l(
            '尚未生成包线、权衡或动态模态数据。完成质量特性、动导数、约束或 Pareto 评估后，工程图谱将自动在此呈现。',
            'No flight envelope, tradeoff, or dynamic mode data yet. Run mass/stability/envelope/tradeoff analyses to populate these diagrams.',
          )}
        </div>
      ) : (
        <div className="envelopes-grid">
          {ledger?.constraint_envelope && (
            <div className="deck-card" data-testid="wb-svg-constraint">
              <div className="deck-card-head">{l('推重比-翼载约束图 (T/W – W/S)', 'Constraint Diagram (T/W – W/S)')}</div>
              <ConstraintEnvelopeSvg
                envelope={ledger.constraint_envelope}
                buildup={ledger.buildup ?? null}
                l={l}
              />
            </div>
          )}

          {ledger?.buildup?.spanwise_profile && ledger.buildup.spanwise_profile.length >= 3 && (
            <div className="deck-card" data-testid="wb-svg-spanwise">
              <div className="deck-card-head">{l('展向升力分布', 'Spanwise Lift')}</div>
              <SpanwiseLoadSvg buildup={ledger.buildup} l={l} />
            </div>
          )}

          {vnEnvelope && (
            <div className="deck-card" data-testid="wb-svg-vn">
              <div className="deck-card-head">{l('V-n 飞行包线', 'V-n Envelope')}</div>
              <VnEnvelopeSvg vn={vnEnvelope} l={l} />
            </div>
          )}

          {(ledger?.weight_balance || cgPotato) && (
            <div className="deck-card" data-testid="wb-svg-cg-sm">
              <div className="deck-card-head">{l('重心包线 (CG Potato)', 'CG Envelope')}</div>
              <CgPotatoSvg wb={ledger?.weight_balance} potato={cgPotato} l={l} />
            </div>
          )}

          {ledger?.dynamics && (
            <div className="deck-card" data-testid="wb-svg-dynamics">
              <div className="deck-card-head">{l('4-DOF 动态模态与配平', 'Dynamic Modes & Trim')}</div>
              <DynamicsModesView dynamics={ledger.dynamics} l={l} />
            </div>
          )}

          {tradeoff && (
            <div className="deck-card" data-testid="wb-svg-pareto">
              <div className="deck-card-head">{l('多学科 Pareto 权衡与敏感性', 'MDO Pareto Tradeoff & Sensitivity')}</div>
              <TradeoffComparisonView
                tradeoff={tradeoff}
                onPreviewCandidate={
                  projectId
                    ? async (ref) => {
                        await previewProjectCandidate(projectId, ref)
                      }
                    : undefined
                }
                onFocusGeom={async (geomId) => {
                  await focusGeomEditor(geomId)
                  useLayoutStore.getState().focusParams()
                }}
                onOpenAdb={
                  projectId
                    ? async (cand) => {
                        if (!cand.adb_artifact_ref) return
                        await openProjectAdbArtifact({
                          projectId,
                          adbRef: cand.adb_artifact_ref,
                          casesRef: cand.cases_artifact_ref,
                          polarRef: cand.polar_artifact_ref,
                          name: `${cand.label || cand.candidate_ref.slice(0, 8)}.adb`,
                        })
                      }
                    : undefined
                }
                l={l}
              />
            </div>
          )}
        </div>
      )}
    </div>
  )
}
